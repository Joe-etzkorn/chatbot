"""The typing session: types fields with a focus lock, resumable stops and pacing.

Each field has a cursor that records exactly what reached the target: the
source position, wrong typo keys still on screen, and whether the current line
still needs its Compensate reset. Before every key-down the session checks the
stop flag, the mouse fail-safe and the foreground window. After a stop it
releases every held key, waits for Resume and the target window, then repairs
the target from the cursor and carries on from the exact character.
"""

from __future__ import annotations

import logging
import math
import random
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum

from autotyper.engine.clock import Clock, VirtualClock
from autotyper.engine.code_mode import (
    CLEAR_AFTER_CURSOR,
    LINE_RESET,
    CodeOptions,
    EditorStrategy,
    in_indentation,
    indentation_end,
    indentation_keys,
    line_start,
    visual_width,
)
from autotyper.engine.focus import Desktop, StaticDesktop, WindowInfo
from autotyper.engine.humanizer import Humanizer, HumanizerConfig, Typo, expected_pause
from autotyper.engine.keyboard import (
    VK_BACK,
    VK_ESCAPE,
    VK_RETURN,
    VK_SHIFT,
    VK_TAB,
    Chord,
    Keyboard,
    KeyboardError,
    SilentKeyboard,
)
from autotyper.engine.pacing import (
    CostProfile,
    FixedPacer,
    PacingControl,
    slot_weight,
    words_per_minute,
)

logger = logging.getLogger(__name__)


class ContentMode(Enum):
    TEXT = "text"
    CODE = "code"


class NewlineKey(Enum):
    ENTER = "enter"
    SHIFT_ENTER = "shift_enter"


class BetweenFields(Enum):
    WAIT_FOR_RESUME = "wait_for_resume"
    AUTO_CONTINUE = "auto_continue"


class SessionState(Enum):
    COUNTDOWN = "countdown"
    WAITING_FOR_TARGET = "waiting_for_target"
    TYPING = "typing"
    STOPPED = "stopped"
    WAITING_NEXT_FIELD = "waiting_next_field"
    FINISHED = "finished"
    ENDED = "ended"
    FAILED = "failed"


class StopReason(Enum):
    USER = "user"
    FOCUS_LOST = "focus_lost"
    FAILSAFE = "failsafe"


@dataclass(frozen=True)
class Field:
    name: str
    text: str
    mode: ContentMode


@dataclass(frozen=True)
class SessionOptions:
    code: CodeOptions = field(default_factory=CodeOptions)
    text_newline: NewlineKey = NewlineKey.SHIFT_ENTER
    countdown: float = 10.0
    resume_delay: float = 2.0
    between_fields: BetweenFields = BetweenFields.WAIT_FOR_RESUME
    between_fields_delay: float = 10.0
    poll_interval: float = 0.05


@dataclass(frozen=True)
class StateChanged:
    state: SessionState
    reason: StopReason | None = None
    detail: str = ""


@dataclass(frozen=True)
class ProgressUpdate:
    done: int
    total: int
    field_index: int
    active_seconds: float
    remaining_seconds: float | None
    wpm: float | None


SessionEvent = StateChanged | ProgressUpdate


@dataclass(frozen=True)
class FieldResult:
    field: Field
    typed: str


@dataclass(frozen=True)
class SessionSummary:
    state: SessionState
    results: tuple[FieldResult, ...]
    started_at: datetime
    ended_at: datetime
    active_seconds: float
    stops: int
    error: str | None = None

    @property
    def chars_typed(self) -> int:
        return sum(len(result.typed) for result in self.results)

    @property
    def wpm(self) -> float | None:
        if self.active_seconds <= 0 or not self.chars_typed:
            return None
        return words_per_minute(self.chars_typed, self.active_seconds)


class Controls:
    """Thread-safe Stop, Resume and End requests, usually from the UI thread."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._end = threading.Event()

    @property
    def stop_event(self) -> threading.Event:
        """Set by Stop and End; wakes waits while typing."""
        return self._stop

    @property
    def end_event(self) -> threading.Event:
        return self._end

    def request_stop(self) -> None:
        self._resume.clear()
        self._stop.set()

    def request_resume(self) -> None:
        self._resume.set()

    def request_end(self) -> None:
        self._end.set()
        self._stop.set()
        self._resume.set()

    def stop_requested(self) -> bool:
        return self._stop.is_set()

    def end_requested(self) -> bool:
        return self._end.is_set()

    def clear_resume(self) -> None:
        """Forget a Resume clicked before the session stopped."""
        self._resume.clear()

    def wait_for_resume(self) -> bool:
        """Block until Resume or End. True means resume."""
        self._resume.wait()
        if self._end.is_set():
            return False
        self._resume.clear()
        self._stop.clear()
        return True


class KeyCostRecorder:
    """Collects the key time spent on each character during a dry run."""

    def __init__(self, length: int) -> None:
        self.costs = [0.0] * length

    def add(self, index: int, seconds: float) -> None:
        if self.costs:
            self.costs[min(max(index, 0), len(self.costs) - 1)] += seconds


class _TypingStoppedError(Exception):
    def __init__(self, reason: StopReason, detail: str = "") -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.detail = detail


class _RunEndedError(Exception):
    pass


@dataclass
class _Cursor:
    pos: int = 0
    garbage: int = 0
    line_reset: bool = False
    safe_until: int = 0
    complete: bool = False

    def advance(self, count: int) -> None:
        self.pos += count

    def add_garbage(self) -> None:
        self.garbage += 1

    def drop_garbage(self) -> None:
        self.garbage -= 1


class TypingSession:
    """Types `fields` in order. Call `run` on a worker thread."""

    def __init__(
        self,
        fields: Sequence[Field],
        *,
        keyboard: Keyboard,
        desktop: Desktop,
        clock: Clock,
        controls: Controls,
        humanizer: Humanizer,
        pacer: PacingControl,
        options: SessionOptions | None = None,
        on_event: Callable[[SessionEvent], None] | None = None,
        recorder: KeyCostRecorder | None = None,
    ) -> None:
        self._fields = tuple(fields)
        self._keyboard = keyboard
        self._desktop = desktop
        self._clock = clock
        self._controls = controls
        self._humanizer = humanizer
        self._pacer = pacer
        self._options = options or SessionOptions()
        self._on_event = on_event
        self._recorder = recorder
        self._cursors = [_Cursor() for _ in self._fields]
        self._total = sum(len(f.text) for f in self._fields)
        self._field_index = 0
        self._offset = 0
        self._target: WindowInfo | None = None
        self._held_keys: list[int] = []
        self._last_hold = 0.0
        self._cost_index = 0
        self._active_total = 0.0
        self._active_since: float | None = None
        self._stops = 0

    def run(self) -> SessionSummary:
        started = datetime.now()
        state = SessionState.FINISHED
        error: str | None = None
        try:
            self._countdown()
            for index in range(len(self._fields)):
                self._field_index = index
                self._offset = sum(len(f.text) for f in self._fields[:index])
                if index:
                    self._between_fields(index)
                self._acquire_target(settle=index > 0)
                self._type_field(index)
        except _RunEndedError:
            state = SessionState.ENDED
        except KeyboardError as exc:
            state = SessionState.FAILED
            error = str(exc)
        finally:
            self._leave_typing()
            self._release_all()
        summary = SessionSummary(
            state=state,
            results=tuple(
                FieldResult(f, f.text[: c.pos])
                for f, c in zip(self._fields, self._cursors, strict=True)
            ),
            started_at=started,
            ended_at=datetime.now(),
            active_seconds=self._active_total,
            stops=self._stops,
            error=error,
        )
        self._emit(StateChanged(state, detail=error or ""))
        return summary

    @property
    def _compensating(self) -> bool:
        return self._options.code.strategy is EditorStrategy.COMPENSATE

    # Run phases

    def _countdown(self) -> None:
        remaining = self._options.countdown
        while remaining > 1e-9:
            self._emit(StateChanged(SessionState.COUNTDOWN, detail=str(math.ceil(remaining))))
            step = remaining - math.ceil(remaining) + 1
            self._idle_sleep(step)
            remaining -= step

    def _between_fields(self, index: int) -> None:
        self._emit(StateChanged(SessionState.WAITING_NEXT_FIELD, detail=self._fields[index].name))
        if self._options.between_fields is BetweenFields.WAIT_FOR_RESUME:
            self._controls.clear_resume()
            if not self._controls.wait_for_resume():
                raise _RunEndedError
        else:
            self._idle_sleep(self._options.between_fields_delay)

    def _acquire_target(self, *, settle: bool) -> None:
        """Lock onto the focused window, waiting while this app has focus."""
        announced = False
        while True:
            if self._controls.end_requested():
                raise _RunEndedError
            window = self._desktop.foreground()
            if window is not None and not window.is_own:
                self._target = window
                break
            if not announced:
                self._emit(StateChanged(SessionState.WAITING_FOR_TARGET))
                announced = True
            self._clock.sleep(self._options.poll_interval, self._controls.end_event)
        if settle:
            self._idle_sleep(self._options.resume_delay)

    def _type_field(self, index: int) -> None:
        field_ = self._fields[index]
        cursor = self._cursors[index]
        self._enter_typing()
        while not cursor.complete:
            try:
                self._advance(field_, cursor)
            except _TypingStoppedError as stop:
                self._leave_typing()
                self._pause_until_resumed(stop)
                self._prepare_resume(field_, cursor)
                self._enter_typing()
        self._leave_typing()

    def _pause_until_resumed(self, stop: _TypingStoppedError) -> None:
        self._release_all()
        self._stops += 1
        reason, detail = stop.reason, stop.detail
        while True:
            self._controls.clear_resume()
            self._emit(StateChanged(SessionState.STOPPED, reason, detail))
            if not self._controls.wait_for_resume():
                raise _RunEndedError
            try:
                self._await_target()
                self._wait(self._options.resume_delay, cost=False)
            except _TypingStoppedError as again:
                reason, detail = again.reason, again.detail
            else:
                return

    def _await_target(self) -> None:
        announced = False
        while True:
            if self._controls.end_requested():
                raise _RunEndedError
            if self._controls.stop_requested():
                raise _TypingStoppedError(StopReason.USER)
            window = self._desktop.foreground()
            target = self._target
            if window is not None and target is not None and window.handle == target.handle:
                return
            if not announced:
                title = self._target.title if self._target else ""
                self._emit(StateChanged(SessionState.WAITING_FOR_TARGET, detail=title))
                announced = True
            self._clock.sleep(self._options.poll_interval, self._controls.stop_event)

    def _prepare_resume(self, field_: Field, cursor: _Cursor) -> None:
        """In Compensate mode, retype a partly typed indentation from the line start."""
        if field_.mode is not ContentMode.CODE or not self._compensating:
            return
        text = field_.text
        start = line_start(text, cursor.pos)
        if (cursor.pos > start or start > 0) and not text[start : cursor.pos].strip(" \t"):
            cursor.pos = start
            cursor.line_reset = True

    # Typing steps; each call sends at most one source unit

    def _advance(self, field_: Field, cursor: _Cursor) -> None:
        text = field_.text
        code = field_.mode is ContentMode.CODE
        self._cost_index = self._offset + cursor.pos
        if cursor.garbage:
            self._press(Chord(VK_BACK), self._humanizer.backspace_gap(), cursor.drop_garbage)
            return
        if cursor.line_reset:
            for chord in LINE_RESET:
                self._press(chord, self._humanizer.control_gap())
            cursor.line_reset = False
            return
        if cursor.pos >= len(text):
            if code and self._compensating and cursor.pos > 0:
                for chord in CLEAR_AFTER_CURSOR:
                    self._press(chord, self._humanizer.control_gap())
            cursor.complete = True
            self._emit_progress()
            return
        if code and in_indentation(text, cursor.pos):
            self._type_indentation_key(text, cursor)
            return
        if text[cursor.pos] == "\n":
            self._type_newline(text, cursor, code=code)
            return
        if cursor.pos >= cursor.safe_until:
            typo = self._humanizer.plan_typo(text, cursor.pos, code=code)
            if typo is not None and self._typeable(typo.keys):
                self._type_typo(typo, cursor, code=code)
                return
        self._type_char(text, cursor, code=code)

    def _type_char(self, text: str, cursor: _Cursor, *, code: bool) -> None:
        index = cursor.pos
        char = text[index]
        if char == "\t":
            if code:
                self._dismiss_suggestions()
            chord = Chord(VK_TAB)
        else:
            chord = self._chord_for(char)
        gap = self._humanizer.source_gap(text, index, shift=chord.uses_shift, code=code)
        self._press(chord, gap, lambda: cursor.advance(1))
        self._after_character(text, index, code=code)

    def _type_newline(self, text: str, cursor: _Cursor, *, code: bool) -> None:
        index = cursor.pos
        if code:
            # Clear first: Esc would collapse a selection left by an interrupted clear.
            if self._compensating:
                for chord in CLEAR_AFTER_CURSOR:
                    self._press(chord, self._humanizer.control_gap())
            self._dismiss_autocomplete(text, index)
            enter = Chord(VK_RETURN)
        elif self._options.text_newline is NewlineKey.SHIFT_ENTER:
            enter = Chord(VK_RETURN, (VK_SHIFT,))
        else:
            enter = Chord(VK_RETURN)
        reset = code and self._compensating

        def applied() -> None:
            cursor.advance(1)
            cursor.line_reset = reset

        gap = self._humanizer.source_gap(text, index, shift=enter.uses_shift, code=code)
        self._press(enter, gap, applied)
        self._after_character(text, index, code=code)

    def _type_indentation_key(self, text: str, cursor: _Cursor) -> None:
        options = self._options.code
        start = line_start(text, cursor.pos)
        end = indentation_end(text, cursor.pos)
        column = visual_width(text[start : cursor.pos], options.tab_width)
        key = indentation_keys(
            text[cursor.pos : end], options.indent_keys, options.tab_width, column
        )[0]
        if key.char == "\t":
            self._dismiss_suggestions()
            chord = Chord(VK_TAB)
        else:
            chord = self._chord_for(" ")
        last = cursor.pos + key.covers - 1
        gap = self._humanizer.key_gap(key.char, shift=False, code=True)
        self._press(chord, gap, lambda: cursor.advance(key.covers))
        self._after_character(text, last, code=True)

    def _type_typo(self, typo: Typo, cursor: _Cursor, *, code: bool) -> None:
        cursor.safe_until = typo.safe_until
        for key in typo.keys:
            chord = self._chord_for(key)
            gap = self._humanizer.key_gap(key, shift=chord.uses_shift, code=code)
            self._press(chord, gap, cursor.add_garbage)
        self._wait(self._humanizer.react_pause() * self._pacer.key_scale)
        while cursor.garbage:
            self._press(Chord(VK_BACK), self._humanizer.backspace_gap(), cursor.drop_garbage)
        self._wait(self._humanizer.retype_pause() * self._pacer.key_scale)

    def _dismiss_autocomplete(self, text: str, index: int) -> None:
        """Esc before Enter when a completion popup may be open after the last word."""
        if index > 0 and text[index - 1] not in " \t\n":
            self._dismiss_suggestions()

    def _dismiss_suggestions(self) -> None:
        """Esc before Tab, which can also accept inline ghost-text suggestions."""
        if self._options.code.dismiss_autocomplete:
            self._press(Chord(VK_ESCAPE), self._humanizer.control_gap())

    def _after_character(self, text: str, index: int, *, code: bool) -> None:
        self._pacer.update(self._offset + index, self._active_seconds())
        self._emit_progress()
        pause = self._humanizer.pause_after(text, index, code=code) * self._pacer.pause_scale
        pause += self._pacer.extra_pause(slot_weight(text, index, code=code))
        self._wait(pause, cost=False)

    # Keys

    def _chord_for(self, char: str) -> Chord:
        chord = self._keyboard.chord_for(char)
        if chord is None:
            raise KeyboardError(f"The keyboard layout can't type {char!r}.")
        return chord

    def _typeable(self, keys: str) -> bool:
        return all(self._keyboard.chord_for(key) is not None for key in keys)

    def _press(
        self, chord: Chord, gap: float, on_applied: Callable[[], None] | None = None
    ) -> None:
        """Press `chord` `gap` seconds after the previous key went down.

        `on_applied` runs as soon as the main key is down, so the cursor counts
        the key even if a stop arrives while it is held.
        """
        scale = self._pacer.key_scale
        hold_scale = min(1.0, scale)
        self._wait(gap * scale - self._last_hold)
        self._last_hold = 0.0
        for modifier in chord.modifiers:
            self._check()
            self._key_down(modifier)
            self._wait(self._humanizer.modifier_lead() * hold_scale)
        self._check()
        self._key_down(chord.vk)
        if on_applied is not None:
            on_applied()
        hold = self._humanizer.hold() * hold_scale
        interrupted = self._nap(hold)
        self._key_up(chord.vk)
        for modifier in reversed(chord.modifiers):
            if not interrupted:
                interrupted = self._nap(self._humanizer.modifier_trail() * hold_scale)
            self._key_up(modifier)
        self._last_hold = hold

    def _key_down(self, vk: int) -> None:
        self._keyboard.key_down(vk)
        self._held_keys.append(vk)

    def _key_up(self, vk: int) -> None:
        self._keyboard.key_up(vk)
        for position in range(len(self._held_keys) - 1, -1, -1):
            if self._held_keys[position] == vk:
                del self._held_keys[position]
                break

    def _release_all(self) -> None:
        while self._held_keys:
            vk = self._held_keys.pop()
            try:
                self._keyboard.key_up(vk)
            except KeyboardError:
                logger.exception("Could not release key 0x%02X", vk)
        self._last_hold = 0.0

    # Waiting and checks

    def _check(self) -> None:
        """Raise if typing must not continue: Stop, End, fail-safe or lost focus."""
        if self._controls.end_requested():
            raise _RunEndedError
        if self._controls.stop_requested():
            raise _TypingStoppedError(StopReason.USER)
        if self._desktop.cursor_in_failsafe_corner():
            raise _TypingStoppedError(StopReason.FAILSAFE)
        window = self._desktop.foreground()
        if window is None or self._target is None or window.handle != self._target.handle:
            raise _TypingStoppedError(StopReason.FOCUS_LOST, window.title if window else "")

    def _wait(self, seconds: float, *, cost: bool = True) -> None:
        """Wait while typing; raises as soon as typing must stop."""
        if seconds <= 0:
            return
        if cost and self._recorder is not None:
            self._recorder.add(self._cost_index, seconds)
        deadline = self._clock.now() + seconds
        while True:
            self._check()
            remaining = deadline - self._clock.now()
            if remaining <= 0:
                return
            self._clock.sleep(
                min(remaining, self._options.poll_interval), self._controls.stop_event
            )

    def _nap(self, seconds: float) -> bool:
        """Wait while a key is down; returns True early if a stop was requested."""
        if self._recorder is not None and seconds > 0:
            self._recorder.add(self._cost_index, seconds)
        deadline = self._clock.now() + seconds
        while True:
            if self._controls.stop_requested():
                return True
            remaining = deadline - self._clock.now()
            if remaining <= 0:
                return False
            self._clock.sleep(
                min(remaining, self._options.poll_interval), self._controls.stop_event
            )

    def _idle_sleep(self, seconds: float) -> None:
        """Wait outside typing; only End interrupts it."""
        deadline = self._clock.now() + seconds
        while True:
            if self._controls.end_requested():
                raise _RunEndedError
            remaining = deadline - self._clock.now()
            if remaining <= 0:
                return
            self._clock.sleep(min(remaining, self._options.poll_interval), self._controls.end_event)

    # Time and events

    def _enter_typing(self) -> None:
        self._active_since = self._clock.now()
        self._emit(StateChanged(SessionState.TYPING))
        self._emit_progress()

    def _leave_typing(self) -> None:
        if self._active_since is not None:
            self._active_total += self._clock.now() - self._active_since
            self._active_since = None

    def _active_seconds(self) -> float:
        if self._active_since is None:
            return self._active_total
        return self._active_total + self._clock.now() - self._active_since

    def _emit_progress(self) -> None:
        if self._on_event is None:
            return
        done = self._offset + self._cursors[self._field_index].pos
        active = self._active_seconds()
        target = self._pacer.target_seconds
        remaining = None if target is None else max(0.0, target - active)
        wpm = words_per_minute(done, active) if active > 0 and done else None
        self._emit(ProgressUpdate(done, self._total, self._field_index, active, remaining, wpm))

    def _emit(self, event: SessionEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)


def estimate_profile(
    fields: Sequence[Field],
    *,
    layout: Keyboard,
    options: SessionOptions | None = None,
    config: HumanizerConfig | None = None,
    seed: int | None = None,
) -> CostProfile:
    """Dry-run the fields in virtual time to learn how long each part takes."""
    config = config or HumanizerConfig()
    dry_options = replace(
        options or SessionOptions(),
        countdown=0.0,
        resume_delay=0.0,
        between_fields=BetweenFields.AUTO_CONTINUE,
        between_fields_delay=0.0,
        poll_interval=math.inf,
    )
    recorder = KeyCostRecorder(sum(len(f.text) for f in fields))
    TypingSession(
        fields,
        keyboard=SilentKeyboard(layout),
        desktop=StaticDesktop(),
        clock=VirtualClock(),
        controls=Controls(),
        humanizer=Humanizer(config, random.Random(seed)),
        pacer=FixedPacer(),
        options=dry_options,
        recorder=recorder,
    ).run()
    pauses: list[float] = []
    slots: list[float] = []
    for item in fields:
        code = item.mode is ContentMode.CODE
        for index in range(len(item.text)):
            pauses.append(expected_pause(config, item.text, index, code=code))
            slots.append(slot_weight(item.text, index, code=code))
    return CostProfile.from_costs(recorder.costs, pauses, slots)
