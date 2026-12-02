import itertools
import random
import threading
import time
from dataclasses import replace

import pytest

from autotyper.engine.clock import RealClock, VirtualClock
from autotyper.engine.code_mode import CodeOptions, EditorStrategy, IndentKeys
from autotyper.engine.focus import StaticDesktop, WindowInfo
from autotyper.engine.humanizer import Humanizer, HumanizerConfig
from autotyper.engine.keyboard import VK_SHIFT, Chord, KeyboardError
from autotyper.engine.pacing import (
    DEFAULT_PRESETS,
    FixedPacer,
    Pacer,
    PacingControl,
    SpeedPreset,
    preset_target_seconds,
    words_per_minute,
)
from autotyper.engine.session import (
    BetweenFields,
    ContentMode,
    Controls,
    Field,
    NewlineKey,
    ProgressUpdate,
    SessionEvent,
    SessionOptions,
    SessionState,
    SessionSummary,
    StateChanged,
    StopReason,
    TypingSession,
    estimate_profile,
)
from autotyper.engine.simulated import (
    CODE_EDITOR,
    COMPLETION,
    PLAIN_EDITOR,
    EditorBehavior,
    SimulatedEditor,
)
from tests.fakes import OTHER, OWN, AutoResumeControls, ChaosKeyboard, FakeDesktop

PARAGRAPHS = (
    "The quarterly report is ready for review. Revenue grew by 12% compared with last "
    "year, while costs stayed flat. Please check the numbers in section 3 before Friday!",
    "Our team shipped two major features: offline mode and faster search. Feedback has "
    "been positive, although a few users asked about export options and dark themes.",
    "Next steps? We'll finalize the budget, confirm the vendor contract (signed in May), "
    'and schedule the training sessions. Questions go to the "ops" channel, as usual.',
)
PROSE = "\n".join(PARAGRAPHS * 6)

PYTHON = '''import os


class Inventory:
    """Track items and their counts."""

    def __init__(self, items=None):
        self.items = dict(items or {})

    def add(self, name, count=1):
        if count <= 0:
            raise ValueError("count must be positive")
        self.items[name] = self.items.get(name, 0) + count
        return self.items[name]

    def report(self):
        lines = [f"{name}: {count}" for name, count in sorted(self.items.items())]
        return "\\n".join(lines)


def main():
    stock = Inventory({"apple": 3, 'pear': 2})
    for item in ["apple", "plum"]:
        stock.add(item)
    print(stock.report())  # show totals
'''

JAVASCRIPT = """function total(items) {
  let sum = 0;
  for (const item of items) {
    if (item.price > 0) {
      sum += item.price * (item.qty || 1);
    }
  }
  return { sum, count: items.length };
}

const data = [{ price: 2, qty: 3 }, { price: 5 }];
console.log(total(data)["sum"]);
"""

TABBED = """func main() {
\tvalues := []int{1, 2, 3}
\tfor _, v := range values {
\t\tif v%2 == 0 {
\t\t\tfmt.Println("even", v)
\t\t}
\t}
}
"""

TYPO_HEAVY = replace(HumanizerConfig(), typo_chance=0.12, code_typo_chance=0.08)
INSTANT = SessionOptions(countdown=0.0, resume_delay=0.0)


def run_session(
    fields: list[Field],
    editor: SimulatedEditor,
    *,
    seed: int = 0,
    config: HumanizerConfig = TYPO_HEAVY,
    options: SessionOptions = INSTANT,
    desktop: FakeDesktop | None = None,
    controls: Controls | None = None,
    clock: VirtualClock | None = None,
    pacer: PacingControl | None = None,
    stop_chance: float = 0.0,
    stop_on_vk: int | None = None,
    events: list[SessionEvent] | None = None,
) -> tuple[SessionSummary, ChaosKeyboard]:
    rng = random.Random(seed)
    desktop = desktop or FakeDesktop()
    clock = clock or VirtualClock()
    controls = controls or AutoResumeControls(editor, desktop, clock)
    keyboard = ChaosKeyboard(editor, desktop, controls, rng, stop_chance, stop_on_vk)
    session = TypingSession(
        fields,
        keyboard=keyboard,
        desktop=desktop,
        clock=clock,
        controls=controls,
        humanizer=Humanizer(config, random.Random(seed + 1000)),
        pacer=pacer or FixedPacer(),
        options=options,
        on_event=events.append if events is not None else None,
    )
    summary = session.run()
    assert editor.held == frozenset()
    return summary, keyboard


def code_options(**changes: object) -> SessionOptions:
    return replace(INSTANT, code=replace(CodeOptions(), **changes))


@pytest.mark.parametrize("newline", list(NewlineKey))
@pytest.mark.parametrize("seed", range(4))
def test_text_mode_types_the_exact_text_with_typos(newline: NewlineKey, seed: int) -> None:
    editor = SimulatedEditor(PLAIN_EDITOR)
    options = replace(INSTANT, text_newline=newline)
    summary, keyboard = run_session(
        [Field("prose", PROSE, ContentMode.TEXT)], editor, seed=seed, options=options
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == PROSE
    assert keyboard.backspaces > 0
    assert summary.chars_typed == len(PROSE)


@pytest.mark.parametrize("source", [PYTHON, JAVASCRIPT, TABBED])
@pytest.mark.parametrize("seed", range(3))
def test_raw_code_mode_is_exact_in_a_plain_editor(source: str, seed: int) -> None:
    editor = SimulatedEditor(PLAIN_EDITOR)
    options = code_options(strategy=EditorStrategy.RAW)
    summary, _ = run_session(
        [Field("code", source, ContentMode.CODE)], editor, seed=seed, options=options
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == source


def test_raw_code_mode_staircases_in_an_auto_indenting_editor() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    run_session(
        [Field("code", PYTHON, ContentMode.CODE)],
        editor,
        options=code_options(strategy=EditorStrategy.RAW),
    )
    assert editor.text != PYTHON


@pytest.mark.parametrize(
    ("source", "indent_keys", "tab_width", "behavior"),
    [
        (PYTHON, IndentKeys.SPACES, 4, CODE_EDITOR),
        (PYTHON, IndentKeys.TAB_PER_LEVEL, 4, CODE_EDITOR),
        (JAVASCRIPT, IndentKeys.SPACES, 2, CODE_EDITOR),
        (JAVASCRIPT, IndentKeys.TAB_PER_LEVEL, 2, replace(CODE_EDITOR, tab_size=2)),
        (TABBED, IndentKeys.SPACES, 4, replace(CODE_EDITOR, tab_inserts_spaces=False)),
        (PYTHON, IndentKeys.SPACES, 4, replace(CODE_EDITOR, overtype=False)),
        (PYTHON, IndentKeys.SPACES, 4, replace(CODE_EDITOR, smart_home=False)),
        (JAVASCRIPT, IndentKeys.SPACES, 2, PLAIN_EDITOR),
    ],
)
@pytest.mark.parametrize("seed", range(3))
def test_compensate_mode_is_exact_despite_editor_features(
    source: str, indent_keys: IndentKeys, tab_width: int, behavior: EditorBehavior, seed: int
) -> None:
    editor = SimulatedEditor(behavior)
    options = code_options(indent_keys=indent_keys, tab_width=tab_width)
    summary, _ = run_session(
        [Field("code", source, ContentMode.CODE)], editor, seed=seed, options=options
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == source


@pytest.mark.parametrize("dismiss", [True, False])
def test_completion_popup_is_dismissed_before_enter(dismiss: bool) -> None:
    editor = SimulatedEditor(EditorBehavior(autocomplete=True))
    options = code_options(strategy=EditorStrategy.RAW, dismiss_autocomplete=dismiss)
    run_session([Field("code", PYTHON, ContentMode.CODE)], editor, options=options)
    assert (editor.text == PYTHON) is dismiss
    assert (COMPLETION in editor.text) is not dismiss


@pytest.mark.parametrize("strategy", list(EditorStrategy))
@pytest.mark.parametrize("dismiss", [True, False])
def test_inline_suggestions_are_dismissed_before_tab(
    strategy: EditorStrategy, dismiss: bool
) -> None:
    behavior = EditorBehavior(inline_suggestions=True, tab_inserts_spaces=True)
    if strategy is EditorStrategy.COMPENSATE:
        behavior = replace(CODE_EDITOR, inline_suggestions=True)
    editor = SimulatedEditor(behavior)
    options = code_options(
        strategy=strategy, indent_keys=IndentKeys.TAB_PER_LEVEL, dismiss_autocomplete=dismiss
    )
    run_session([Field("code", PYTHON, ContentMode.CODE)], editor, options=options)
    assert (editor.text == PYTHON) is dismiss


@pytest.mark.parametrize("seed", range(12))
def test_random_stops_and_focus_loss_keep_text_exact(seed: int) -> None:
    editor = SimulatedEditor(PLAIN_EDITOR)
    desktop = FakeDesktop(rng=random.Random(seed), loss_chance=0.002)
    events: list[SessionEvent] = []
    summary, keyboard = run_session(
        [Field("prose", PROSE[:900], ContentMode.TEXT)],
        editor,
        seed=seed,
        desktop=desktop,
        stop_chance=0.01,
        events=events,
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == PROSE[:900]
    stopped = [e for e in events if isinstance(e, StateChanged) and e.state is SessionState.STOPPED]
    assert summary.stops == len(stopped) > 0
    assert {e.reason for e in stopped} == {StopReason.USER, StopReason.FOCUS_LOST}
    assert keyboard.backspaces > 0


@pytest.mark.parametrize(
    ("source", "indent_keys", "behavior"),
    [
        (PYTHON, IndentKeys.SPACES, CODE_EDITOR),
        (PYTHON, IndentKeys.TAB_PER_LEVEL, CODE_EDITOR),
        (JAVASCRIPT, IndentKeys.SPACES, replace(CODE_EDITOR, overtype=False)),
        (TABBED, IndentKeys.SPACES, replace(CODE_EDITOR, tab_inserts_spaces=False)),
    ],
)
@pytest.mark.parametrize("seed", range(10))
def test_random_stops_in_compensate_mode_keep_code_exact(
    source: str, indent_keys: IndentKeys, behavior: EditorBehavior, seed: int
) -> None:
    editor = SimulatedEditor(behavior)
    desktop = FakeDesktop(rng=random.Random(seed), loss_chance=0.003)
    summary, _ = run_session(
        [Field("code", source, ContentMode.CODE)],
        editor,
        seed=seed,
        desktop=desktop,
        stop_chance=0.04,
        options=code_options(indent_keys=indent_keys, tab_width=4),
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == source
    assert summary.stops > 0


@pytest.mark.parametrize("mode", list(ContentMode))
def test_stop_while_shift_is_held_releases_it_and_stays_exact(mode: ContentMode) -> None:
    text = "Hello World, Shift Keys Everywhere: A B C!\n" * 3
    editor = SimulatedEditor(PLAIN_EDITOR)
    options = replace(INSTANT, code=replace(CodeOptions(), strategy=EditorStrategy.RAW))
    summary, _ = run_session([Field("t", text, mode)], editor, stop_on_vk=VK_SHIFT, options=options)
    assert editor.text == text
    assert summary.stops > 5


def test_focus_loss_reports_the_new_window() -> None:
    events: list[SessionEvent] = []
    desktop = FakeDesktop(rng=random.Random(1), loss_chance=0.01)
    run_session(
        [Field("t", PROSE[:300], ContentMode.TEXT)],
        SimulatedEditor(),
        desktop=desktop,
        events=events,
    )
    stopped = [e for e in events if isinstance(e, StateChanged) and e.state is SessionState.STOPPED]
    assert stopped
    assert all(e.reason is StopReason.FOCUS_LOST and e.detail == OTHER.title for e in stopped)


def test_failsafe_corner_stops_typing() -> None:
    editor = SimulatedEditor()
    desktop = FakeDesktop()
    events: list[SessionEvent] = []

    class CornerKeyboard(ChaosKeyboard):
        def key_down(self, vk: int) -> None:
            super().key_down(vk)
            if self.editor.key_downs == 20:
                self.desktop.corner = True

    clock = VirtualClock()
    controls = AutoResumeControls(editor, desktop, clock)
    session = TypingSession(
        [Field("t", PROSE[:200], ContentMode.TEXT)],
        keyboard=CornerKeyboard(editor, desktop, controls),
        desktop=desktop,
        clock=clock,
        controls=controls,
        humanizer=Humanizer(rng=random.Random(2)),
        pacer=FixedPacer(),
        options=INSTANT,
        on_event=events.append,
    )
    summary = session.run()
    assert editor.text == PROSE[:200]
    stopped = [e for e in events if isinstance(e, StateChanged) and e.state is SessionState.STOPPED]
    assert [e.reason for e in stopped] == [StopReason.FAILSAFE]
    assert summary.stops == 1


def test_resume_waits_until_the_target_has_focus_again() -> None:
    editor = SimulatedEditor()
    clock = VirtualClock()
    desktop = FakeDesktop()
    controls = AutoResumeControls(editor, desktop, clock, restore_focus=False)
    events: list[SessionEvent] = []

    class LoseFocusOnce(ChaosKeyboard):
        def key_down(self, vk: int) -> None:
            super().key_down(vk)
            if self.editor.key_downs == 30:
                self.desktop.window = OTHER
                self.desktop.focus_after_checks = 25

    session = TypingSession(
        [Field("t", PROSE[:200], ContentMode.TEXT)],
        keyboard=LoseFocusOnce(editor, desktop, controls),
        desktop=desktop,
        clock=clock,
        controls=controls,
        humanizer=Humanizer(rng=random.Random(3)),
        pacer=FixedPacer(),
        options=INSTANT,
        on_event=events.append,
    )
    session.run()
    assert editor.text == PROSE[:200]
    states = [e.state for e in events if isinstance(e, StateChanged)]
    stopped_at = states.index(SessionState.STOPPED)
    assert states[stopped_at + 1] is SessionState.WAITING_FOR_TARGET
    assert states[stopped_at + 2] is SessionState.TYPING


def test_start_waits_while_this_app_has_focus() -> None:
    editor = SimulatedEditor()
    desktop = FakeDesktop(window=OWN, focus_after_checks=10)
    events: list[SessionEvent] = []
    run_session(
        [Field("t", "hello there", ContentMode.TEXT)], editor, desktop=desktop, events=events
    )
    states = [e.state for e in events if isinstance(e, StateChanged)]
    assert states[:2] == [SessionState.WAITING_FOR_TARGET, SessionState.TYPING]
    assert editor.text == "hello there"


def test_end_run_stops_and_reports_what_was_typed() -> None:
    editor = SimulatedEditor()
    controls_box: list[Controls] = []

    class EndAfter(ChaosKeyboard):
        def key_down(self, vk: int) -> None:
            super().key_down(vk)
            if self.editor.key_downs == 120:
                controls_box[0].request_end()

    desktop = FakeDesktop()
    clock = VirtualClock()
    controls = AutoResumeControls(editor, desktop, clock)
    controls_box.append(controls)
    session = TypingSession(
        [Field("a", PROSE, ContentMode.TEXT), Field("b", "never typed", ContentMode.TEXT)],
        keyboard=EndAfter(editor, desktop, controls),
        desktop=desktop,
        clock=clock,
        controls=controls,
        humanizer=Humanizer(TYPO_HEAVY, random.Random(4)),
        pacer=FixedPacer(),
        options=INSTANT,
    )
    summary = session.run()
    assert summary.state is SessionState.ENDED
    first, second = summary.results
    assert 0 < len(first.typed) < len(PROSE)
    assert PROSE.startswith(first.typed)
    assert editor.text.startswith(first.typed)
    assert second.typed == ""
    assert editor.held == frozenset()


def test_end_while_stopped_ends_the_run() -> None:
    class EndWhenStopped(Controls):
        def wait_for_resume(self) -> bool:
            self.request_end()
            return super().wait_for_resume()

    editor = SimulatedEditor()
    desktop = FakeDesktop()
    summary, _ = run_session(
        [Field("t", PROSE[:200], ContentMode.TEXT)],
        editor,
        desktop=desktop,
        controls=EndWhenStopped(),
        stop_on_vk=0x45,
    )
    assert summary.state is SessionState.ENDED
    assert summary.stops == 1


@pytest.mark.parametrize("between", list(BetweenFields))
def test_fields_are_typed_in_order(between: BetweenFields) -> None:
    editor = SimulatedEditor()
    desktop = FakeDesktop()
    clock = VirtualClock()
    controls = AutoResumeControls(editor, desktop, clock, stopped_seconds=0.0)
    events: list[SessionEvent] = []
    options = replace(INSTANT, between_fields=between, between_fields_delay=3.0)
    summary, _ = run_session(
        [
            Field("one", "first part. ", ContentMode.TEXT),
            Field("two", "second part.", ContentMode.TEXT),
        ],
        editor,
        desktop=desktop,
        clock=clock,
        controls=controls,
        options=options,
        events=events,
    )
    assert editor.text == "first part. second part."
    assert [r.typed for r in summary.results] == ["first part. ", "second part."]
    waiting = [
        e
        for e in events
        if isinstance(e, StateChanged) and e.state is SessionState.WAITING_NEXT_FIELD
    ]
    assert [e.detail for e in waiting] == ["two"]
    assert controls.resumes == (1 if between is BetweenFields.WAIT_FOR_RESUME else 0)
    assert summary.stops == 0


def test_countdown_counts_whole_seconds() -> None:
    events: list[SessionEvent] = []
    run_session(
        [Field("t", "hi", ContentMode.TEXT)],
        SimulatedEditor(),
        options=replace(INSTANT, countdown=3.0),
        events=events,
    )
    countdown = [
        e.detail
        for e in events
        if isinstance(e, StateChanged) and e.state is SessionState.COUNTDOWN
    ]
    assert countdown == ["3", "2", "1"]


def test_keyboard_failure_ends_the_run_with_an_error() -> None:
    class Failing(ChaosKeyboard):
        def key_down(self, vk: int) -> None:
            if self.editor.key_downs == 15:
                raise KeyboardError("blocked by UIPI")
            super().key_down(vk)

    editor = SimulatedEditor()
    desktop = FakeDesktop()
    clock = VirtualClock()
    controls = AutoResumeControls(editor, desktop, clock)
    session = TypingSession(
        [Field("t", "Some Text With Capitals", ContentMode.TEXT)],
        keyboard=Failing(editor, desktop, controls),
        desktop=desktop,
        clock=clock,
        controls=controls,
        humanizer=Humanizer(rng=random.Random(5)),
        pacer=FixedPacer(),
        options=INSTANT,
    )
    summary = session.run()
    assert summary.state is SessionState.FAILED
    assert summary.error == "blocked by UIPI"
    assert editor.held == frozenset()


def test_untypeable_character_fails_instead_of_being_skipped() -> None:
    editor = SimulatedEditor()
    summary, _ = run_session([Field("t", "caf\u00e9", ContentMode.TEXT)], editor)
    assert summary.state is SessionState.FAILED
    assert "can't type" in (summary.error or "")
    assert editor.text == "caf"


def test_progress_reaches_the_total() -> None:
    events: list[SessionEvent] = []
    run_session([Field("t", PROSE[:400], ContentMode.TEXT)], SimulatedEditor(), events=events)
    progress = [e for e in events if isinstance(e, ProgressUpdate)]
    assert progress[-1].done == progress[-1].total == 400
    assert progress[-1].wpm is not None
    assert all(a.done <= b.done for a, b in itertools.pairwise(progress))


def paced_run(
    fields: list[Field],
    target: float,
    seed: int,
    *,
    stop_chance: float = 0.0,
    clock: VirtualClock | None = None,
) -> SessionSummary:
    profile = estimate_profile(fields, layout=SimulatedEditor(), seed=seed)
    pacer = Pacer(profile, target, rng=random.Random(seed + 7))
    editor = SimulatedEditor(PLAIN_EDITOR if fields[0].mode is ContentMode.TEXT else CODE_EDITOR)
    summary, _ = run_session(
        fields,
        editor,
        seed=seed + 1,
        config=HumanizerConfig(),
        pacer=pacer,
        stop_chance=stop_chance,
        clock=clock,
    )
    assert summary.state is SessionState.FINISHED
    assert editor.text == "".join(f.text for f in fields)
    return summary


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("minutes", [10.0, 30.0, 60.0])
def test_total_time_lands_within_tolerance(seed: int, minutes: float) -> None:
    target = minutes * 60
    summary = paced_run([Field("prose", PROSE, ContentMode.TEXT)], target, seed)
    assert abs(summary.active_seconds - target) <= max(0.02 * target, 30.0)


@pytest.mark.parametrize("seed", range(3))
def test_total_time_for_code_lands_within_tolerance(seed: int) -> None:
    target = 12 * 60.0
    fields = [Field("code", PYTHON * 2, ContentMode.CODE)]
    summary = paced_run(fields, target, seed)
    assert abs(summary.active_seconds - target) <= max(0.02 * target, 30.0)


def test_stopped_time_does_not_count_toward_the_target() -> None:
    target = 20 * 60.0
    clock = VirtualClock()
    summary = paced_run(
        [Field("prose", PROSE, ContentMode.TEXT)], target, seed=11, stop_chance=0.005, clock=clock
    )
    assert summary.stops > 0
    assert abs(summary.active_seconds - target) <= max(0.02 * target, 30.0)
    stopped_seconds = clock.now() - summary.active_seconds
    assert stopped_seconds >= 30.0 * summary.stops


@pytest.mark.parametrize("preset", list(SpeedPreset))
def test_speed_presets_produce_their_wpm_range(preset: SpeedPreset) -> None:
    wpm_range = DEFAULT_PRESETS[preset]
    rng = random.Random(3)
    target = preset_target_seconds(len(PROSE), 0, wpm_range, rng)
    summary = paced_run([Field("prose", PROSE, ContentMode.TEXT)], target, seed=5)
    wpm = words_per_minute(len(PROSE), summary.active_seconds)
    assert wpm_range.low * 0.97 <= wpm <= wpm_range.high * 1.03


def test_estimate_profile_covers_every_character() -> None:
    fields = [Field("a", PROSE[:300], ContentMode.TEXT), Field("b", PYTHON, ContentMode.CODE)]
    profile = estimate_profile(fields, layout=SimulatedEditor(), seed=1)
    assert profile.length == 300 + len(PYTHON)
    assert profile.key_suffix[0] > 0
    assert profile.pause_suffix[0] > 0
    assert profile.slot_suffix[0] > 0
    assert profile.key_suffix[-1] == 0.0


def test_stop_takes_effect_within_100_ms_in_real_time() -> None:
    editor = SimulatedEditor()
    key_times: list[float] = []
    stopped: list[float] = []

    class Timed:
        def chord_for(self, char: str) -> Chord | None:
            return editor.chord_for(char)

        def key_down(self, vk: int) -> None:
            key_times.append(time.monotonic())
            editor.key_down(vk)

        def key_up(self, vk: int) -> None:
            editor.key_up(vk)

    def on_event(event: SessionEvent) -> None:
        if isinstance(event, StateChanged) and event.state is SessionState.STOPPED:
            stopped.append(time.monotonic())

    controls = Controls()
    config = replace(HumanizerConfig(), word_pause=(1.0, 1.5, 2.0), typo_chance=0.0)
    session = TypingSession(
        [Field("t", "word " * 200, ContentMode.TEXT)],
        keyboard=Timed(),
        desktop=StaticDesktop(WindowInfo(handle=1, title="Editor")),
        clock=RealClock(),
        controls=controls,
        humanizer=Humanizer(config, random.Random(6)),
        pacer=FixedPacer(),
        options=INSTANT,
        on_event=on_event,
    )
    worker = threading.Thread(target=session.run)
    worker.start()
    try:
        for delay in (0.3, 0.9):
            time.sleep(delay)
            requested = time.monotonic()
            controls.request_stop()
            deadline = requested + 2.0
            while len(stopped) < (1 if delay == 0.3 else 2) and time.monotonic() < deadline:
                time.sleep(0.005)
            assert stopped[-1] - requested < 0.1
            assert all(t < requested + 0.005 for t in key_times)
            assert editor.held == frozenset()
            controls.request_resume()
    finally:
        controls.request_end()
        worker.join(timeout=2.0)
    assert not worker.is_alive()
