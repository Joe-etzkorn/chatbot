import queue
import random
import time
from dataclasses import replace
from datetime import datetime

import pytest

from autotyper.engine.clock import VirtualClock
from autotyper.engine.focus import StaticDesktop
from autotyper.engine.pacing import SpeedPreset, TimingMode
from autotyper.engine.session import (
    ContentMode,
    ProgressUpdate,
    SessionState,
    StateChanged,
)
from autotyper.engine.simulated import CODE_EDITOR, SimulatedEditor
from autotyper.runner import (
    FieldDraft,
    Platform,
    RunController,
    RunEvent,
    RunFinished,
    TimingChoice,
    estimate_text,
    format_duration,
    plan_run,
)
from autotyper.storage.settings import Settings
from autotyper.text.sanitizer import Category

SETTINGS = Settings(countdown_seconds=0, resume_delay_seconds=0.0)
SPEED = TimingChoice(TimingMode.SPEED, SpeedPreset.NORMAL)
EDITOR_CAN_TYPE = SimulatedEditor().chord_for


def can_type(char: str) -> bool:
    return EDITOR_CAN_TYPE(char) is not None


def test_plan_drops_empty_fields_and_normalizes_code_newlines() -> None:
    drafts = [
        FieldDraft("empty", "", ContentMode.TEXT),
        FieldDraft("code", "a = 1\r\nb = 2\r\n", ContentMode.CODE),
        FieldDraft("text", "Line one\nLine two", ContentMode.TEXT),
    ]
    plan = plan_run(drafts, SETTINGS, SPEED, can_type=can_type)
    assert plan.ready
    assert [f.name for f in plan.fields] == ["code", "text"]
    assert plan.fields[0].text == "a = 1\nb = 2\n"
    assert plan.chars == len("a = 1\nb = 2\n") + len("Line one\nLine two")
    assert plan.timing.value == "normal"


def test_plan_with_nothing_to_type_is_not_ready() -> None:
    plan = plan_run([FieldDraft("a", "", ContentMode.TEXT)], SETTINGS, SPEED, can_type=can_type)
    assert not plan.ready
    assert plan.problem == "There is nothing to type."


def test_plan_reports_blockers_and_hidden_summary() -> None:
    drafts = [
        FieldDraft("ok", "plain text", ContentMode.TEXT),
        FieldDraft("bad", "caf\u00e9\u200b and \u201cquotes\u201d", ContentMode.TEXT),
    ]
    plan = plan_run(drafts, SETTINGS, SPEED, can_type=can_type)
    assert not plan.ready
    assert not plan.problem
    assert [(b.field_index, b.field_name) for b in plan.blockers] == [(1, "bad")] * 4
    assert {b.finding.category for b in plan.blockers} == {
        Category.UNTYPEABLE,
        Category.INVISIBLE,
        Category.TYPOGRAPHIC,
    }
    assert plan.hidden_summary == {"untypeable": 1, "invisible": 1, "typographic": 2}


def test_speed_plan_uses_the_middle_of_the_range_without_rng() -> None:
    text = "x" * 1000
    drafts = [FieldDraft("t", text, ContentMode.TEXT)]
    steady = plan_run(drafts, SETTINGS, SPEED, can_type=can_type)
    assert steady.required_wpm == pytest.approx(35.0)
    assert plan_run(drafts, SETTINGS, SPEED, can_type=can_type).target_seconds == (
        steady.target_seconds
    )
    for seed in range(20):
        varied = plan_run(drafts, SETTINGS, SPEED, can_type=can_type, rng=random.Random(seed))
        assert 30.0 <= varied.required_wpm <= 40.0


def test_code_is_planned_slower_than_text() -> None:
    text_plan = plan_run(
        [FieldDraft("t", "x" * 500, ContentMode.TEXT)], SETTINGS, SPEED, can_type=can_type
    )
    code_plan = plan_run(
        [FieldDraft("c", "x" * 500, ContentMode.CODE)], SETTINGS, SPEED, can_type=can_type
    )
    assert code_plan.target_seconds > text_plan.target_seconds


def test_total_time_plan_checks_feasibility() -> None:
    drafts = [FieldDraft("t", "word " * 600, ContentMode.TEXT)]
    ok = plan_run(
        drafts, SETTINGS, TimingChoice(TimingMode.TOTAL_TIME, total_seconds=900), can_type=can_type
    )
    assert ok.ready
    assert ok.target_seconds == 900.0
    assert ok.required_wpm == pytest.approx(40.0)
    assert ok.timing.value == "900"

    too_fast = plan_run(
        drafts, SETTINGS, TimingChoice(TimingMode.TOTAL_TIME, total_seconds=60), can_type=can_type
    )
    assert not too_fast.ready
    assert "faster" in too_fast.problem

    slow = TimingChoice(TimingMode.TOTAL_TIME, total_seconds=36000)
    assert not plan_run(drafts, SETTINGS, slow, can_type=can_type).ready
    allowed = replace(slow, allow_long_breaks=True)
    assert plan_run(drafts, SETTINGS, allowed, can_type=can_type).ready


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 s"),
        (42.4, "42 s"),
        (125, "2 min 5 s"),
        (600, "10 min"),
        (725, "12 min"),
        (3600, "1 h"),
        (4320, "1 h 12 min"),
    ],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text


def test_estimate_text_includes_the_finish_time() -> None:
    plan = plan_run(
        [FieldDraft("t", "word " * 600, ContentMode.TEXT)],
        SETTINGS,
        TimingChoice(TimingMode.TOTAL_TIME, total_seconds=1800),
        can_type=can_type,
    )
    text = estimate_text(plan, countdown=10, now=datetime(2026, 12, 2, 14, 59, 50))
    assert text == "About 30 min, finishes around 15:30, 20 WPM"


def drain(controller: RunController, timeout: float = 10.0) -> list[RunEvent]:
    events: list[RunEvent] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            event = controller.events.get(timeout=0.05)
        except queue.Empty:
            continue
        events.append(event)
        if isinstance(event, RunFinished):
            return events
    raise AssertionError("run did not finish in time")


def test_controller_runs_a_plan_to_completion() -> None:
    editor = SimulatedEditor(CODE_EDITOR)
    controller = RunController(Platform(editor, StaticDesktop(), VirtualClock))
    drafts = [FieldDraft("code", "def f(x):\n    return x * 2\n", ContentMode.CODE)]
    plan = plan_run(drafts, SETTINGS, SPEED, can_type=can_type)
    controller.start(plan, SETTINGS, seed=3)
    events = drain(controller)
    finished = events[-1]
    assert isinstance(finished, RunFinished)
    assert finished.summary.state is SessionState.FINISHED
    assert finished.plan is plan
    assert editor.text == drafts[0].text
    assert any(isinstance(e, ProgressUpdate) for e in events)
    assert controller.state is SessionState.FINISHED
    assert not controller.running


def test_controller_refuses_plans_that_are_not_ready() -> None:
    controller = RunController(Platform(SimulatedEditor(), StaticDesktop(), VirtualClock))
    empty = plan_run([], SETTINGS, SPEED, can_type=can_type)
    with pytest.raises(ValueError, match="nothing to type"):
        controller.start(empty, SETTINGS)


def test_controller_stops_resumes_and_ends_in_real_time() -> None:
    editor = SimulatedEditor()
    controller = RunController(Platform(editor, StaticDesktop()))
    text = "slow and steady typing " * 40
    plan = plan_run([FieldDraft("t", text, ContentMode.TEXT)], SETTINGS, SPEED, can_type=can_type)
    controller.start(plan, SETTINGS, seed=1)
    with pytest.raises(RuntimeError, match="already in progress"):
        controller.start(plan, SETTINGS)

    def wait_for(state: SessionState) -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                event = controller.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if isinstance(event, StateChanged) and event.state is state:
                return
        raise AssertionError(f"no {state} event")

    wait_for(SessionState.TYPING)
    time.sleep(0.3)
    controller.toggle()
    wait_for(SessionState.STOPPED)
    typed = editor.text
    time.sleep(0.3)
    assert editor.text == typed
    controller.toggle()
    wait_for(SessionState.TYPING)
    time.sleep(0.3)
    controller.end()
    finished = next(e for e in drain(controller) if isinstance(e, RunFinished))
    assert finished.summary.state is SessionState.ENDED
    assert finished.summary.stops == 1
    assert text.startswith(finished.summary.results[0].typed)
    assert len(finished.summary.results[0].typed) > len(typed)


def test_controller_reports_unexpected_errors() -> None:
    class Broken(SimulatedEditor):
        def key_down(self, vk: int) -> None:
            raise ZeroDivisionError

    controller = RunController(Platform(Broken(), StaticDesktop(), VirtualClock))
    plan = plan_run([FieldDraft("t", "abc", ContentMode.TEXT)], SETTINGS, SPEED, can_type=can_type)
    controller.start(plan, SETTINGS)
    events = drain(controller)
    finished = events[-1]
    assert isinstance(finished, RunFinished)
    assert finished.summary.state is SessionState.FAILED
    assert finished.summary.error == "ZeroDivisionError"
    assert isinstance(events[-2], StateChanged)
    assert events[-2].state is SessionState.FAILED
