import json
import time
from dataclasses import replace
from pathlib import Path

from autotyper.engine.clock import RealClock
from autotyper.engine.focus import StaticDesktop
from autotyper.engine.pacing import TimingMode
from autotyper.engine.session import ContentMode, SessionState, StateChanged, StopReason
from autotyper.engine.simulated import CODE_EDITOR, SimulatedEditor
from autotyper.storage.history import TaskType
from autotyper.storage.settings import Settings
from autotyper.system import HOTKEY_END, HOTKEY_TOGGLE
from autotyper.text.sanitizer import Category
from autotyper.ui import theme
from autotyper.ui.app import INDENT_SAMPLE, describe_state, format_clock
from autotyper.ui.dialogs import BlockingDialog
from tests.fakes import OTHER, TARGET, FakeDesktop
from tests.ui.conftest import FAST, Harness, MakeHarness

PROSE = "The report is ready. Please review section 3 before Friday!\nThanks, the team."


def wait_for_text(harness: Harness, length: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while len(harness.editor.text) < length:
        assert time.monotonic() < deadline, "typing did not progress"
        time.sleep(0.01)


def click_segment(widget: object, value: str) -> None:
    """Click one option of a CTkSegmentedButton, running its command."""
    widget._buttons_dict[value].invoke()  # type: ignore[attr-defined]


def test_window_has_three_tabs_and_one_empty_field(harness: Harness) -> None:
    app = harness.app
    for name in ("Typer", "History", "Settings"):
        app.tabs.tab(name)
    assert app.tabs.get() == "Typer"
    assert len(app.typer.cards) == 1
    assert app.typer.cards[0].text == ""
    assert app.typer.estimate.cget("text") == "There is nothing to type."


def test_timing_modes_are_exclusive_and_saved(harness: Harness) -> None:
    typer = harness.app.typer
    assert typer.speed_controls_enabled
    assert all(entry.cget("state") == "disabled" for entry in typer.duration_entries)

    click_segment(typer.timing_mode, "Total time")
    assert not typer.speed_controls_enabled
    assert all(entry.cget("state") == "normal" for entry in typer.duration_entries)
    assert typer.long_breaks_box.cget("state") == "normal"
    assert harness.settings_store.load().timing_mode is TimingMode.TOTAL_TIME

    click_segment(typer.timing_mode, "Speed")
    assert typer.long_breaks_box.cget("state") == "disabled"
    assert harness.settings_store.load().timing_mode is TimingMode.SPEED


def test_estimate_reports_duration_and_problems(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("word " * 600)
    app.refresh_estimate()
    assert app.typer.estimate.cget("text").startswith("About ")

    click_segment(app.typer.timing_mode, "Total time")
    app.typer.hours.set("0")
    app.typer.minutes.set("1")
    app.refresh_estimate()
    assert "faster" in app.typer.estimate.cget("text")
    assert app.typer.estimate.cget("text_color") == theme.ERROR_COLOR


def test_fields_can_be_added_moved_and_removed(harness: Harness) -> None:
    typer = harness.app.typer
    first = typer.cards[0]
    second = typer.add_field(text="second", mode=ContentMode.CODE)
    assert [c.name for c in typer.cards] == ["Field 1", "Field 2"]
    typer.move_field(second, -1)
    assert typer.cards == [second, first]
    typer.move_field(second, -1)
    assert typer.cards == [second, first]
    typer.remove_field(second)
    assert typer.cards == [first]
    first.set_text("keep me out")
    typer.remove_field(first)
    assert typer.cards == [first]
    assert first.text == ""


def test_hidden_characters_are_flagged_cleaned_and_undone(harness: Harness) -> None:
    app = harness.app
    card = app.typer.cards[0]
    original = "a\u200bb \u201cq\u201d"
    card.set_text(original)
    assert card.badge.cget("text") == "3 can't be typed"
    assert len(card.textbox.tag_ranges("blocking")) == 6

    app.open_clean(card)
    dialog = app.hidden_dialog
    assert dialog is not None
    assert set(dialog.choices) == {Category.INVISIBLE, Category.TYPOGRAPHIC}
    dialog.clean()
    assert card.text == 'ab "q"'
    assert card.badge.cget("text") == "No hidden characters"
    assert card.can_undo_clean
    app.update()
    assert card.can_undo_clean
    card.undo_clean()
    assert card.text == original


def test_nothing_to_clean_is_reported(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("all fine")
    app.open_clean(app.typer.cards[0])
    assert app.hidden_dialog is None
    assert "nothing to clean" in app.typer.status.cget("text")


def test_type_all_runs_and_saves_to_history(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text(PROSE)
    app.type_all()
    assert app.pill is not None
    assert app.state() == "withdrawn"
    assert harness.system.no_activate == [app.pill.winfo_id()]

    harness.finish_run()
    assert harness.editor.text == PROSE
    assert app.pill is None
    assert app.state() == "normal"
    assert harness.system.awake == [True, False]
    dialog = app.save_dialog
    assert dialog is not None
    assert dialog.title_entry.get().startswith("The report is ready.")
    dialog.set_title("Weekly report")
    dialog.save()

    entries = harness.history.search()
    assert [e.title for e in entries] == ["Weekly report"]
    entry = entries[0]
    assert entry.task_type is TaskType.TEXT
    assert entry.fields[0].content == PROSE
    assert entry.timing_mode is TimingMode.SPEED
    assert entry.chars == len(PROSE)
    assert app.save_dialog is None
    assert "Saved" in app.typer.status.cget("text")
    assert app.history_tab.selected is not None


def test_save_dialog_requires_a_title(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("short text")
    app.type_all()
    harness.finish_run()
    dialog = app.save_dialog
    assert dialog is not None
    dialog.set_title("   ")
    assert dialog.save_button.cget("state") == "disabled"
    dialog.save()
    assert harness.history.search() == []
    dialog.discard()
    assert app.save_dialog is None
    assert harness.history.search() == []


def test_type_this_field_types_only_that_field(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("first ")
    second = app.typer.add_field(text="second")
    app.type_field(second)
    harness.finish_run()
    assert harness.editor.text == "second"


def test_blocking_characters_can_be_replaced_before_typing(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("caf\u00e9 au lait")
    app.type_all()
    dialog = app.blocking_dialog
    assert dialog is not None
    assert not app.controller.running
    dialog.choose(BlockingDialog.REPLACE)
    assert app.typer.cards[0].text == "cafe au lait"
    harness.finish_run()
    assert harness.editor.text == "cafe au lait"


def test_blocking_characters_can_be_removed_or_cancelled(harness: Harness) -> None:
    app = harness.app
    card = app.typer.cards[0]
    card.set_text("caf\u00e9")
    app.type_all()
    assert app.blocking_dialog is not None
    app.blocking_dialog.cancel()
    assert not app.controller.running
    assert card.text == "caf\u00e9"
    app.type_all()
    assert app.blocking_dialog is not None
    app.blocking_dialog.choose(BlockingDialog.REMOVE)
    assert card.text == "caf"
    harness.finish_run()


def test_infeasible_total_time_does_not_start(harness: Harness) -> None:
    app = harness.app
    app.typer.cards[0].set_text("word " * 600)
    click_segment(app.typer.timing_mode, "Total time")
    app.typer.hours.set("0")
    app.typer.minutes.set("1")
    app.type_all()
    assert not app.controller.running
    assert "faster" in app.typer.status.cget("text")


def test_focus_loss_alerts_and_notifies(make_harness: MakeHarness) -> None:
    desktop = FakeDesktop()

    class LosesFocus(SimulatedEditor):
        def key_down(self, vk: int) -> None:
            super().key_down(vk)
            if self.key_downs == 15:
                desktop.window = OTHER

    harness = make_harness(editor=LosesFocus(), desktop=desktop)
    app = harness.app
    app.typer.cards[0].set_text(PROSE)
    app.type_all()
    harness.wait_for_state(SessionState.STOPPED)
    app.process_events()
    assert app.pill is not None
    assert app.pill.state_label.cget("text") == "Stopped: focus moved to Chat"
    assert app.pill.resume_button.cget("state") == "normal"
    assert harness.system.notifications == [("AutoTyper stopped", "Stopped: focus moved to Chat")]
    assert ("alert.wav", False) in harness.player.played

    desktop.window = TARGET
    app.controller.resume()
    harness.finish_run()
    assert harness.editor.text == PROSE


def test_hotkeys_stop_resume_and_end(make_harness: MakeHarness) -> None:
    harness = make_harness(clock_factory=RealClock)
    app = harness.app
    app.typer.cards[0].set_text("steady typing " * 60)
    app.type_all()
    wait_for_text(harness, 5)

    harness.system.keys = {HOTKEY_TOGGLE}
    app.poll_hotkeys()
    harness.wait_for_state(SessionState.STOPPED)
    typed = len(harness.editor.text)
    app.poll_hotkeys()
    harness.system.keys = set()
    app.poll_hotkeys()
    harness.system.keys = {HOTKEY_TOGGLE}
    app.poll_hotkeys()
    wait_for_text(harness, typed + 5)
    harness.system.keys = {HOTKEY_END}
    app.poll_hotkeys()
    harness.finish_run()

    dialog = app.save_dialog
    assert dialog is not None
    assert dialog.heading.cget("text") == "Save what was typed so far?"
    dialog.save()
    entry = harness.history.search()[0]
    assert entry.stops == 1
    assert entry.status.value == "ended_early"


def test_alarm_rings_near_the_end_and_stops_from_the_save_dialog(make_harness: MakeHarness) -> None:
    harness = make_harness(settings=replace(FAST, alarm_start_percent=50, alarm_max_minutes=5))
    app = harness.app
    app.typer.cards[0].set_text(PROSE)
    app.type_all()
    harness.finish_run()
    assert app.alarm is not None
    assert app.alarm.ringing
    dialog = app.save_dialog
    assert dialog is not None
    dialog.alarm_button.invoke()
    assert not app.alarm.ringing
    dialog.discard()


def test_indent_test_types_the_sample_exactly(make_harness: MakeHarness) -> None:
    harness = make_harness(editor=SimulatedEditor(CODE_EDITOR))
    harness.app.indent_test()
    harness.finish_run()
    assert harness.editor.text == INDENT_SAMPLE


def test_loading_a_history_entry_fills_the_typer(harness: Harness) -> None:
    app = harness.app
    card = app.typer.cards[0]
    card.set_text("print('x')\n")
    card.set_mode(ContentMode.CODE)
    app.type_all()
    harness.finish_run()
    assert app.save_dialog is not None
    app.save_dialog.save()
    app.typer.set_fields([])
    assert app.typer.cards[0].text == ""

    app.tabs.set("History")
    app.history_tab.load_selected()
    assert app.tabs.get() == "Typer"
    [loaded] = app.typer.cards
    assert (loaded.text, loaded.mode) == ("print('x')\n", ContentMode.CODE)


def test_settings_changes_are_saved_and_reset(harness: Harness) -> None:
    app = harness.app
    tab = app.settings_tab
    tab.numbers["countdown_seconds"].set("3")
    tab.flags["dismiss_autocomplete"].set(False)
    click_segment(tab.choices["tab_width"], "2")
    tab.flush()
    saved = harness.settings_store.load()
    assert (saved.countdown_seconds, saved.dismiss_autocomplete, saved.tab_width) == (3, False, 2)
    assert app.settings == saved

    click_segment(app.typer.timing_mode, "Total time")
    tab.numbers["typo_chance"].set("5")
    tab.flush()
    saved = harness.settings_store.load()
    assert saved.timing_mode is TimingMode.TOTAL_TIME
    assert saved.typo_chance == 0.05

    tab.reset()
    assert harness.settings_store.load() == Settings()
    assert app.typer.timing().mode is TimingMode.SPEED
    assert tab.numbers["countdown_seconds"].get() == "10"


def test_unreadable_numbers_keep_their_last_value(harness: Harness) -> None:
    tab = harness.app.settings_tab
    tab.numbers["countdown_seconds"].set("soon")
    tab.flush()
    assert harness.settings_store.load().countdown_seconds == 0


def test_closing_during_a_run_ends_it(make_harness: MakeHarness) -> None:
    harness = make_harness(clock_factory=RealClock, desktop=StaticDesktop())
    app = harness.app
    app.typer.cards[0].set_text("steady typing " * 60)
    app.type_all()
    harness.wait_for_state(SessionState.TYPING)
    harness.prompts.answer = False
    app.close()
    assert app.controller.running
    harness.prompts.answer = True
    app.close()
    assert not app.controller.running
    assert harness.system.closed


def test_describe_state() -> None:
    lost = describe_state(StateChanged(SessionState.STOPPED, StopReason.FOCUS_LOST, "Slack"))
    assert (lost.text, lost.can_stop, lost.can_resume) == (
        "Stopped: focus moved to Slack",
        False,
        True,
    )
    corner = describe_state(StateChanged(SessionState.STOPPED, StopReason.FAILSAFE))
    assert corner.text == "Stopped: mouse in the top-left corner"
    assert describe_state(StateChanged(SessionState.TYPING)).can_stop
    assert describe_state(StateChanged(SessionState.COUNTDOWN, detail="3")).text.startswith(
        "Starting in 3"
    )
    waiting = describe_state(StateChanged(SessionState.WAITING_NEXT_FIELD, detail="Part 2"))
    assert waiting.can_resume
    assert "Part 2" in waiting.text
    assert describe_state(StateChanged(SessionState.FAILED, detail="boom")).text == "Failed: boom"


def test_format_clock() -> None:
    assert format_clock(0) == "0:00"
    assert format_clock(75.4) == "1:15"
    assert format_clock(3725) == "1:02:05"


def test_export_writes_the_listed_runs(harness: Harness, tmp_path: Path) -> None:
    app = harness.app
    app.typer.cards[0].set_text("export me")
    app.type_all()
    harness.finish_run()
    assert app.save_dialog is not None
    app.save_dialog.save()
    harness.prompts.save_path = str(tmp_path / "out.json")
    app.history_tab.export()
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert [item["fields"][0]["content"] for item in data] == ["export me"]
