"""Typer tab: the fields to type and the timing panel."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence

import customtkinter as ctk

from autotyper.engine.pacing import SpeedPreset, TimingMode
from autotyper.engine.session import ContentMode
from autotyper.runner import FieldDraft, TimingChoice
from autotyper.storage.settings import Settings
from autotyper.text.sanitizer import Report
from autotyper.ui import theme
from autotyper.ui.field_card import FieldCard

_TIMING_LABELS = {TimingMode.SPEED: "Speed", TimingMode.TOTAL_TIME: "Total time"}
_PRESET_LABELS = {SpeedPreset.LOW: "Low", SpeedPreset.NORMAL: "Normal", SpeedPreset.HIGH: "High"}
_TIMING_BY_LABEL = {label: mode for mode, label in _TIMING_LABELS.items()}
_PRESET_BY_LABEL = {label: preset for preset, label in _PRESET_LABELS.items()}


def parse_duration(hours: str, minutes: str, seconds: str) -> int:
    """Total seconds from three entry boxes; blanks count as 0, junk as invalid (-1)."""
    total = 0
    for value, factor in ((hours, 3600), (minutes, 60), (seconds, 1)):
        value = value.strip()
        if not value:
            continue
        if not value.isdigit():
            return -1
        total += int(value) * factor
    return total


class TyperTab(ctk.CTkFrame):
    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        settings: Settings,
        checker: Callable[[str, ContentMode], Report],
        on_type_all: Callable[[], None],
        on_type_field: Callable[[FieldCard], None],
        on_clean: Callable[[FieldCard], None],
        on_indent_test: Callable[[], None],
        on_help: Callable[[], None],
        on_timing_change: Callable[[TimingChoice], None],
        on_fields_change: Callable[[], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._checker = checker
        self._on_type_field = on_type_field
        self._on_clean = on_clean
        self._on_timing_change = on_timing_change
        self._on_fields_change = on_fields_change
        self._tab_width = settings.tab_width
        self._cards: list[FieldCard] = []
        self._loading = False
        self._speed_controls_enabled = True

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.fields_frame = ctk.CTkScrollableFrame(self, corner_radius=theme.RADIUS)
        self.fields_frame.grid(row=0, column=0, sticky="nsew", padx=(0, theme.PAD))
        ctk.CTkButton(self, text="+ Add field", command=self.add_field).grid(
            row=1, column=0, sticky="w", pady=(theme.PAD, 0)
        )

        panel = ctk.CTkFrame(self, corner_radius=theme.RADIUS, width=300)
        panel.grid(row=0, column=1, rowspan=2, sticky="ns")
        ctk.CTkLabel(panel, text="Timing", font=theme.title_font()).pack(
            padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.SMALL_PAD), anchor="w"
        )
        self.timing_mode = ctk.CTkSegmentedButton(
            panel, values=list(_TIMING_LABELS.values()), command=lambda _v: self._timing_changed()
        )
        self.timing_mode.pack(padx=theme.PAD * 2, pady=theme.SMALL_PAD, fill="x")

        ctk.CTkLabel(panel, text="Speed").pack(padx=theme.PAD * 2, anchor="w")
        self.preset = ctk.CTkSegmentedButton(
            panel, values=list(_PRESET_LABELS.values()), command=lambda _v: self._timing_changed()
        )
        self.preset.pack(padx=theme.PAD * 2, pady=(0, theme.PAD), fill="x")

        ctk.CTkLabel(panel, text="Total time (hours, minutes, seconds)").pack(
            padx=theme.PAD * 2, anchor="w"
        )
        duration = ctk.CTkFrame(panel, fg_color="transparent")
        duration.pack(padx=theme.PAD * 2, pady=(0, theme.SMALL_PAD), fill="x")
        self.hours = ctk.StringVar(self)
        self.minutes = ctk.StringVar(self)
        self.seconds = ctk.StringVar(self)
        self.duration_entries: list[ctk.CTkEntry] = []
        for variable, unit in ((self.hours, "h"), (self.minutes, "m"), (self.seconds, "s")):
            entry = ctk.CTkEntry(
                duration, width=56, textvariable=variable, corner_radius=theme.RADIUS
            )
            entry.pack(side="left")
            ctk.CTkLabel(duration, text=unit, width=18).pack(side="left", padx=(2, theme.SMALL_PAD))
            variable.trace_add("write", lambda *_args: self._timing_changed())
            self.duration_entries.append(entry)
        self.long_breaks = tk.BooleanVar(self)
        self.long_breaks_box = ctk.CTkCheckBox(
            panel,
            text="Allow long breaks",
            variable=self.long_breaks,
            command=self._timing_changed,
            corner_radius=theme.RADIUS // 2,
        )
        self.long_breaks_box.pack(padx=theme.PAD * 2, pady=theme.SMALL_PAD, anchor="w")

        self.estimate = ctk.CTkLabel(panel, text="", justify="left", wraplength=260)
        self.estimate.pack(padx=theme.PAD * 2, pady=theme.PAD, anchor="w")

        self.show_whitespace = tk.BooleanVar(self)
        ctk.CTkCheckBox(
            panel,
            text="Show whitespace",
            variable=self.show_whitespace,
            command=self._whitespace_changed,
            corner_radius=theme.RADIUS // 2,
        ).pack(padx=theme.PAD * 2, pady=theme.SMALL_PAD, anchor="w")

        self.type_all_button = ctk.CTkButton(
            panel, text="Type all", height=40, font=theme.title_font(), command=on_type_all
        )
        self.type_all_button.pack(
            padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.SMALL_PAD), fill="x"
        )
        ctk.CTkButton(panel, text="Indent test", command=on_indent_test).pack(
            padx=theme.PAD * 2, pady=theme.SMALL_PAD, fill="x"
        )
        ctk.CTkButton(panel, text="Help", command=on_help, fg_color="gray").pack(
            padx=theme.PAD * 2, pady=theme.SMALL_PAD, fill="x"
        )
        self.status = ctk.CTkLabel(panel, text="", justify="left", wraplength=260)
        self.status.pack(padx=theme.PAD * 2, pady=theme.PAD, anchor="w")

        self.set_timing(
            TimingChoice(
                settings.timing_mode,
                settings.speed_preset,
                settings.total_seconds,
                settings.allow_long_breaks,
            )
        )
        self.add_field()

    @property
    def cards(self) -> list[FieldCard]:
        return list(self._cards)

    @property
    def speed_controls_enabled(self) -> bool:
        """True while the Speed presets are active and the Total time inputs are not."""
        return self._speed_controls_enabled

    def add_field(
        self, name: str | None = None, text: str = "", mode: ContentMode = ContentMode.TEXT
    ) -> FieldCard:
        card = FieldCard(
            self.fields_frame,
            name=name or f"Field {len(self._cards) + 1}",
            text=text,
            mode=mode,
            tab_width=self._tab_width,
            checker=self._checker,
            on_move=self.move_field,
            on_remove=self.remove_field,
            on_type=self._on_type_field,
            on_clean=self._on_clean,
            on_change=self._on_fields_change,
        )
        card.set_show_whitespace(bool(self.show_whitespace.get()))
        self._cards.append(card)
        self._repack()
        self._on_fields_change()
        return card

    def remove_field(self, card: FieldCard) -> None:
        if len(self._cards) == 1:
            card.set_text("")
            return
        self._cards.remove(card)
        card.destroy()
        self._repack()
        self._on_fields_change()

    def move_field(self, card: FieldCard, delta: int) -> None:
        index = self._cards.index(card)
        target = min(max(index + delta, 0), len(self._cards) - 1)
        if target != index:
            self._cards.insert(target, self._cards.pop(index))
            self._repack()
            self._on_fields_change()

    def set_fields(self, fields: Sequence[FieldDraft]) -> None:
        for card in self._cards:
            card.destroy()
        self._cards = []
        for item in fields or [FieldDraft("Field 1", "", ContentMode.TEXT)]:
            self.add_field(item.name, item.text, item.mode)

    def drafts(self) -> list[FieldDraft]:
        return [card.draft() for card in self._cards]

    def set_tab_width(self, width: int) -> None:
        self._tab_width = width
        for card in self._cards:
            card.set_tab_width(width)

    def timing(self) -> TimingChoice:
        mode = _TIMING_BY_LABEL.get(str(self.timing_mode.get()), TimingMode.SPEED)
        preset = _PRESET_BY_LABEL.get(str(self.preset.get()), SpeedPreset.NORMAL)
        seconds = parse_duration(self.hours.get(), self.minutes.get(), self.seconds.get())
        return TimingChoice(mode, preset, seconds, bool(self.long_breaks.get()))

    def set_timing(self, choice: TimingChoice) -> None:
        self._loading = True
        try:
            self.timing_mode.set(_TIMING_LABELS[choice.mode])
            self.preset.set(_PRESET_LABELS[choice.preset])
            hours, rest = divmod(max(choice.total_seconds, 0), 3600)
            minutes, seconds = divmod(rest, 60)
            self.hours.set(str(hours))
            self.minutes.set(str(minutes))
            self.seconds.set(str(seconds) if seconds else "")
            self.long_breaks.set(choice.allow_long_breaks)
        finally:
            self._loading = False
        self._update_timing_controls()

    def set_estimate(self, text: str, color: tuple[str, str] = theme.MUTED_COLOR) -> None:
        self.estimate.configure(text=text, text_color=color)

    def set_status(self, text: str, color: tuple[str, str] = theme.MUTED_COLOR) -> None:
        self.status.configure(text=text, text_color=color)

    def set_running(self, running: bool) -> None:
        self.type_all_button.configure(state="disabled" if running else "normal")

    def _repack(self) -> None:
        for card in self._cards:
            card.pack_forget()
        for card in self._cards:
            card.pack(fill="x", expand=True, padx=theme.SMALL_PAD, pady=theme.SMALL_PAD)

    def _timing_changed(self) -> None:
        if self._loading:
            return
        self._update_timing_controls()
        self._on_timing_change(self.timing())

    def _update_timing_controls(self) -> None:
        speed = self.timing().mode is TimingMode.SPEED
        self._speed_controls_enabled = speed
        self.preset.configure(state="normal" if speed else "disabled")
        state = "disabled" if speed else "normal"
        for entry in self.duration_entries:
            entry.configure(state=state)
        self.long_breaks_box.configure(state=state)

    def _whitespace_changed(self) -> None:
        for card in self._cards:
            card.set_show_whitespace(bool(self.show_whitespace.get()))
