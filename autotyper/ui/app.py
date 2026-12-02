"""Main window: the tabs, the run flow, the progress pill and the save dialog."""

from __future__ import annotations

import logging
import queue
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import customtkinter as ctk

from autotyper.alarm import Alarm
from autotyper.engine.pacing import SpeedPreset, TimingMode
from autotyper.engine.session import (
    ContentMode,
    ProgressUpdate,
    SessionState,
    StateChanged,
    StopReason,
)
from autotyper.runner import (
    FieldDraft,
    Platform,
    RunController,
    RunEvent,
    RunFinished,
    RunPlan,
    TimingChoice,
    estimate_text,
    format_duration,
    plan_run,
)
from autotyper.storage.history import (
    HistoryEntry,
    HistoryStore,
    TaskType,
    default_title,
    entry_from_summary,
    task_type_for,
)
from autotyper.storage.settings import Settings, SettingsStore
from autotyper.system import HOTKEY_END, HOTKEY_TOGGLE, HotkeyWatcher, SystemHooks
from autotyper.text.sanitizer import Category, Report, clean, resolve_blocking, scan
from autotyper.ui import theme
from autotyper.ui.dialogs import (
    BlockingDialog,
    HelpDialog,
    HiddenCharsDialog,
    ModalPrompts,
    Prompts,
    SaveDialog,
)
from autotyper.ui.field_card import FieldCard
from autotyper.ui.history_tab import HistoryTab
from autotyper.ui.pill import ProgressPill
from autotyper.ui.settings_tab import SettingsTab
from autotyper.ui.typer_tab import TyperTab

logger = logging.getLogger(__name__)

POLL_MS = 50
ESTIMATE_DELAY_MS = 300
_DOT = " \u00b7 "

INDENT_SAMPLE = """\
def greet(names):
    for name in names:
        if name:
            print(f"Hello, {name}!")
        else:
            print('Hello, stranger.')
    return len(names)


const total = (items) => {
  let sum = 0;
  for (const item of items) {
    sum += item.price;
  }
  return sum;
};
"""


@dataclass(frozen=True)
class Services:
    """Everything the app talks to; tests pass fakes."""

    platform: Platform
    settings_store: SettingsStore
    history: HistoryStore
    alarm_factory: Callable[[Settings], Alarm]
    system_factory: Callable[[int], SystemHooks]
    prompts_factory: Callable[[ctk.CTk], Prompts] = ModalPrompts
    now: Callable[[], datetime] = datetime.now


@dataclass(frozen=True)
class StateView:
    text: str
    color: tuple[str, str]
    can_stop: bool
    can_resume: bool


def describe_state(event: StateChanged) -> StateView:
    """What the progress pill shows for a session state."""
    state = event.state
    if state is SessionState.COUNTDOWN:
        return StateView(
            f"Starting in {event.detail}... click into the target window",
            theme.MUTED_COLOR,
            True,
            False,
        )
    if state is SessionState.WAITING_FOR_TARGET:
        suffix = f": {event.detail}" if event.detail else ""
        return StateView(f"Waiting for the target window{suffix}", theme.WARNING_COLOR, True, False)
    if state is SessionState.TYPING:
        return StateView("Typing", theme.OK_COLOR, True, False)
    if state is SessionState.STOPPED:
        if event.reason is StopReason.FOCUS_LOST:
            text = f"Stopped: focus moved to {event.detail or 'another window'}"
        elif event.reason is StopReason.FAILSAFE:
            text = "Stopped: mouse in the top-left corner"
        else:
            text = "Stopped"
        return StateView(text, theme.WARNING_COLOR, False, True)
    if state is SessionState.WAITING_NEXT_FIELD:
        return StateView(
            f"Next field: {event.detail}. Press Resume when ready", theme.WARNING_COLOR, False, True
        )
    if state is SessionState.FINISHED:
        return StateView("Finished", theme.OK_COLOR, False, False)
    if state is SessionState.ENDED:
        return StateView("Ended", theme.MUTED_COLOR, False, False)
    return StateView(f"Failed: {event.detail}", theme.ERROR_COLOR, False, False)


def format_clock(seconds: float) -> str:
    total = max(0, round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class AutoTyperApp(ctk.CTk):
    def __init__(self, services: Services) -> None:
        self.services = services
        self.settings = services.settings_store.load()
        ctk.set_appearance_mode(self.settings.theme.value)
        ctk.set_default_color_theme(theme.ACCENT_THEME)
        super().__init__()
        self.title("AutoTyper")
        self.geometry("1180x760")
        self.minsize(960, 620)
        self.prompts = services.prompts_factory(self)
        self.update_idletasks()
        self.system = services.system_factory(self.winfo_id())
        self.controller = RunController(services.platform)
        self.hotkeys = HotkeyWatcher(self.system)
        self.alarm: Alarm | None = None
        self.pill: ProgressPill | None = None
        self.save_dialog: SaveDialog | None = None
        self.hidden_dialog: HiddenCharsDialog | None = None
        self.blocking_dialog: BlockingDialog | None = None
        self._plan: RunPlan | None = None
        self._alarm_started = False
        self._estimate_job: str | None = None

        self.tabs = ctk.CTkTabview(self, corner_radius=theme.RADIUS)
        self.tabs.pack(fill="both", expand=True, padx=theme.PAD, pady=(0, theme.PAD))
        for name in ("Typer", "History", "Settings"):
            self.tabs.add(name)
        self.typer = TyperTab(
            self.tabs.tab("Typer"),
            settings=self.settings,
            checker=self.check,
            on_type_all=self.type_all,
            on_type_field=self.type_field,
            on_clean=self.open_clean,
            on_indent_test=self.indent_test,
            on_help=self.show_help,
            on_timing_change=self.on_timing_change,
            on_fields_change=self.schedule_estimate,
        )
        self.typer.pack(fill="both", expand=True)
        self.history_tab = HistoryTab(
            self.tabs.tab("History"),
            store=services.history,
            prompts=self.prompts,
            on_load=self.load_entry,
        )
        self.history_tab.pack(fill="both", expand=True)
        self.settings_tab = SettingsTab(
            self.tabs.tab("Settings"),
            settings=self.settings,
            prompts=self.prompts,
            on_change=self.on_settings_change,
        )
        self.settings_tab.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_estimate()
        self._poll_job: str | None = self.after(POLL_MS, self._poll)

    # Checking and cleaning

    def can_type(self, char: str) -> bool:
        return char in "\n\t" or self.services.platform.keyboard.chord_for(char) is not None

    def check(self, text: str, mode: ContentMode) -> Report:
        return scan(text, code=mode is ContentMode.CODE, can_type=self.can_type)

    def open_clean(self, card: FieldCard) -> None:
        report = card.check_now()
        if report.is_clean:
            self.typer.set_status(f"{card.name}: nothing to clean.", theme.OK_COLOR)
            return
        code = card.mode is ContentMode.CODE
        self.hidden_dialog = HiddenCharsDialog(
            self,
            field_name=card.name,
            report=report,
            selected=self.settings.code_fixes if code else self.settings.text_fixes,
            on_clean=lambda categories: self._clean(card, categories),
        )

    def _clean(self, card: FieldCard, categories: frozenset[Category]) -> None:
        self.hidden_dialog = None
        code = card.mode is ContentMode.CODE
        result = clean(card.text, categories, code=code, can_type=self.can_type)
        card.apply_clean(result.text, result.changes)
        self.schedule_estimate()

    # Estimate and settings

    def schedule_estimate(self) -> None:
        if self._estimate_job is not None:
            self.after_cancel(self._estimate_job)
        self._estimate_job = self.after(ESTIMATE_DELAY_MS, self.refresh_estimate)

    def refresh_estimate(self) -> None:
        self._estimate_job = None
        plan = plan_run(
            self.typer.drafts(), self.settings, self.typer.timing(), can_type=self.can_type
        )
        if not plan.fields:
            self.typer.set_estimate(plan.problem)
        elif plan.problem:
            self.typer.set_estimate(plan.problem, theme.ERROR_COLOR)
        else:
            text = estimate_text(
                plan, countdown=self.settings.countdown_seconds, now=self.services.now()
            )
            if plan.blockers:
                count = len(plan.blockers)
                self.typer.set_estimate(
                    f"{text}. {count} characters can't be typed yet.", theme.WARNING_COLOR
                )
            else:
                self.typer.set_estimate(text)

    def on_timing_change(self, choice: TimingChoice) -> None:
        self.settings = replace(
            self.settings,
            timing_mode=choice.mode,
            speed_preset=choice.preset,
            total_seconds=choice.total_seconds
            if choice.total_seconds > 0
            else self.settings.total_seconds,
            allow_long_breaks=choice.allow_long_breaks,
        )
        self.settings_tab.set_base(self.settings)
        self._save_settings()
        self.schedule_estimate()

    def on_settings_change(self, settings: Settings) -> None:
        previous = self.settings
        self.settings = settings
        self._save_settings()
        if settings.theme is not previous.theme:
            ctk.set_appearance_mode(settings.theme.value)
        if settings.tab_width != previous.tab_width:
            self.typer.set_tab_width(settings.tab_width)
        timing = TimingChoice(
            settings.timing_mode,
            settings.speed_preset,
            settings.total_seconds,
            settings.allow_long_breaks,
        )
        if timing != self.typer.timing():
            self.typer.set_timing(timing)
        self.schedule_estimate()

    def _save_settings(self) -> None:
        try:
            self.services.settings_store.save(self.settings)
        except OSError:
            logger.exception("Could not save the settings")
            self.typer.set_status("Couldn't save the settings.", theme.ERROR_COLOR)

    # Starting a run

    def type_all(self) -> None:
        self._start_cards(self.typer.cards)

    def type_field(self, card: FieldCard) -> None:
        self._start_cards([card])

    def indent_test(self) -> None:
        if self.controller.running:
            return
        plan = plan_run(
            [FieldDraft("Indent test", INDENT_SAMPLE, ContentMode.CODE)],
            self.settings,
            TimingChoice(TimingMode.SPEED, SpeedPreset.HIGH),
            can_type=self.can_type,
            rng=random.Random(),
        )
        if not plan.ready:
            self.typer.set_status(
                "The indent test sample can't be typed with this keyboard layout.",
                theme.ERROR_COLOR,
            )
            return
        self._begin(plan)

    def _start_cards(self, cards: Sequence[FieldCard]) -> None:
        if self.controller.running:
            return
        plan = plan_run(
            [card.draft() for card in cards],
            self.settings,
            self.typer.timing(),
            can_type=self.can_type,
            rng=random.Random(),
        )
        if plan.blockers:
            self.blocking_dialog = BlockingDialog(
                self,
                blockers=plan.blockers,
                on_choice=lambda choice: self._resolve_blockers(cards, choice),
            )
            return
        if not plan.ready:
            self.typer.set_status(plan.problem, theme.ERROR_COLOR)
            return
        self._begin(plan)

    def _resolve_blockers(self, cards: Sequence[FieldCard], choice: str | None) -> None:
        self.blocking_dialog = None
        if choice is None:
            return
        for card in cards:
            result = resolve_blocking(
                card.text,
                code=card.mode is ContentMode.CODE,
                can_type=self.can_type,
                replace=choice == BlockingDialog.REPLACE,
            )
            if result.changes:
                card.set_text(result.text)
        self._start_cards(cards)

    def _begin(self, plan: RunPlan) -> None:
        self._plan = plan
        self._alarm_started = False
        if self.alarm is not None:
            self.alarm.stop()
        self.alarm = self.services.alarm_factory(self.settings)
        try:
            self.alarm.prepare()
        except OSError:
            logger.exception("Could not prepare the alarm sounds")
        self.system.keep_awake(True)
        self.typer.set_running(True)
        self.typer.set_status("Typing...")
        self.pill = ProgressPill(
            self,
            on_stop=self.controller.stop,
            on_resume=self.controller.resume,
            on_end=self.controller.end,
        )
        self.pill.show_state(
            f"Starting in {self.settings.countdown_seconds}... click into the target window"
        )
        self.pill.update_idletasks()
        self.system.make_no_activate(self.pill.winfo_id())
        self.withdraw()
        self.controller.start(plan, self.settings)

    # Running

    def _poll(self) -> None:
        self.process_events()
        if self.controller.running:
            self.poll_hotkeys()
        self._poll_job = self.after(POLL_MS, self._poll)

    def poll_hotkeys(self) -> None:
        for key in self.hotkeys.poll():
            if key == HOTKEY_TOGGLE:
                self.controller.toggle()
            elif key == HOTKEY_END:
                self.controller.end()

    def process_events(self) -> None:
        while True:
            try:
                event = self.controller.events.get_nowait()
            except queue.Empty:
                return
            self._handle(event)

    def _handle(self, event: RunEvent) -> None:
        if isinstance(event, RunFinished):
            self._finish(event)
        elif isinstance(event, StateChanged):
            self._show_state(event)
        else:
            self._show_progress(event)

    def _show_state(self, event: StateChanged) -> None:
        view = describe_state(event)
        if self.pill is not None:
            self.pill.show_state(view.text, view.color)
            self.pill.set_buttons(stop=view.can_stop, resume=view.can_resume)
        lost_focus = event.state is SessionState.STOPPED and event.reason is StopReason.FOCUS_LOST
        if lost_focus and self.settings.focus_loss_alert:
            if self.alarm is not None:
                self.alarm.alert()
            self.system.notify("AutoTyper stopped", view.text)

    def _show_progress(self, event: ProgressUpdate) -> None:
        fraction = event.done / event.total if event.total else 0.0
        parts = [
            f"{fraction:.0%}",
            f"{event.done:,}/{event.total:,} chars",
            f"{format_clock(event.active_seconds)} elapsed",
        ]
        if event.remaining_seconds is not None:
            finish = self.services.now() + timedelta(seconds=event.remaining_seconds)
            parts += [f"~{format_clock(event.remaining_seconds)} left", f"finishes {finish:%H:%M}"]
        if event.wpm is not None:
            parts.append(f"{event.wpm:.0f} WPM")
        field_text = ""
        if self._plan is not None and self._plan.fields:
            count = len(self._plan.fields)
            name = self._plan.fields[min(event.field_index, count - 1)].name
            field_text = f"Field {event.field_index + 1} of {count}: {name}"
        if self.pill is not None:
            self.pill.show_progress(fraction, _DOT.join(parts), field_text)
        settings = self.settings
        if (
            settings.alarm_enabled
            and not self._alarm_started
            and fraction * 100 >= settings.alarm_start_percent
            and self.alarm is not None
        ):
            self._alarm_started = True
            self.alarm.start()

    def _finish(self, finished: RunFinished) -> None:
        summary = finished.summary
        self.system.keep_awake(False)
        if self.pill is not None:
            self.pill.destroy()
            self.pill = None
        self.deiconify()
        self.lift()
        self.typer.set_running(False)
        chars = summary.chars_typed
        if summary.state is SessionState.FINISHED:
            self.typer.set_status(
                f"Finished: {chars:,} characters in {format_duration(summary.active_seconds)}.",
                theme.OK_COLOR,
            )
        elif summary.state is SessionState.ENDED:
            self.typer.set_status(f"Ended early after {chars:,} characters.", theme.WARNING_COLOR)
        else:
            self.typer.set_status(f"Typing failed: {summary.error}", theme.ERROR_COLOR)
            self.stop_alarm()
            self.prompts.show_message("Typing failed", summary.error or "Unknown error")
            return
        if not chars:
            self.stop_alarm()
            return
        typed = [result for result in summary.results if result.typed]
        ringing = self.alarm is not None and self.alarm.ringing
        self.save_dialog = SaveDialog(
            self,
            default_title=default_title([r.typed for r in typed], summary.started_at),
            task_type=task_type_for(r.field.mode for r in typed),
            partial=summary.state is not SessionState.FINISHED,
            on_save=lambda title, task_type, notes: self._save(finished, title, task_type, notes),
            on_discard=self._discard,
            on_stop_alarm=self.stop_alarm if ringing else None,
        )

    def _save(self, finished: RunFinished, title: str, task_type: TaskType, notes: str) -> None:
        entry = entry_from_summary(
            finished.summary,
            title=title,
            task_type=task_type,
            timing_mode=finished.plan.timing.mode,
            timing_value=finished.plan.timing.value,
            notes=notes,
            hidden_summary=finished.plan.hidden_summary,
        )
        run_id = self.services.history.add(entry)
        self.save_dialog = None
        self.stop_alarm()
        self.history_tab.refresh(select_id=run_id)
        self.typer.set_status(f'Saved "{title}" to the history.', theme.OK_COLOR)

    def _discard(self) -> None:
        self.save_dialog = None
        self.stop_alarm()

    def stop_alarm(self) -> None:
        if self.alarm is not None:
            self.alarm.stop()

    # Other actions

    def load_entry(self, entry: HistoryEntry) -> None:
        self.typer.set_fields([FieldDraft(f.name, f.content, f.mode) for f in entry.fields])
        self.tabs.set("Typer")
        self.typer.set_status(f'Loaded "{entry.title}".')
        self.schedule_estimate()

    def show_help(self) -> None:
        HelpDialog(self)

    def close(self) -> None:
        if self.controller.running:
            if not self.prompts.confirm("Quit AutoTyper", "A run is in progress. End it and quit?"):
                return
            self.controller.end()
            self.controller.join(3.0)
        self.stop_alarm()
        self.system.close()
        self.services.history.close()
        self.destroy()

    def destroy(self) -> None:
        for job in (self._poll_job, self._estimate_job):
            if job is not None:
                self.after_cancel(job)
        self._poll_job = None
        self._estimate_job = None
        super().destroy()
