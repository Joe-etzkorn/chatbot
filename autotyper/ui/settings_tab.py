"""Settings tab: every setting in one form, saved automatically."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from typing import Any

import customtkinter as ctk

from autotyper.storage.settings import Settings
from autotyper.text.sanitizer import Category
from autotyper.ui import theme
from autotyper.ui.dialogs import Prompts

SAVE_DELAY_MS = 400

# Settings chosen from a few options: name -> {label: stored value}.
CHOICES: dict[str, dict[str, Any]] = {
    "text_newline": {"Shift+Enter": "shift_enter", "Enter": "enter"},
    "code_strategy": {"Compensate": "compensate", "Raw": "raw"},
    "indent_keys": {"Spaces": "spaces", "Tab per level": "tab_per_level"},
    "tab_width": {"2": 2, "4": 4, "8": 8},
    "between_fields": {"Wait for Resume": "wait_for_resume", "Continue": "auto_continue"},
    "theme": {"System": "system", "Light": "light", "Dark": "dark"},
}

# Numeric settings: name -> (label, factor between the stored and shown value).
NUMBERS: dict[str, tuple[str, float]] = {
    "typo_chance": ("Typo rate (%)", 100.0),
    "countdown_seconds": ("Countdown (seconds)", 1.0),
    "resume_delay_seconds": ("Resume delay (seconds)", 1.0),
    "between_fields_seconds": ("Continue after (seconds)", 1.0),
    "alarm_start_percent": ("Alarm starts at (% typed)", 1.0),
    "alarm_max_minutes": ("Alarm rings for at most (minutes)", 1.0),
}

FLAGS: dict[str, str] = {
    "dismiss_autocomplete": "Dismiss autocomplete (Esc before Enter and Tab)",
    "focus_loss_alert": "Alert and notify when focus is lost",
    "alarm_enabled": "Ring an alarm near the end of a run",
}

WPM_ROWS: dict[str, str] = {
    "low_wpm": "Low (WPM from, to)",
    "normal_wpm": "Normal (WPM from, to)",
    "high_wpm": "High (WPM from, to)",
}

FIXABLE = (
    Category.INVISIBLE,
    Category.BIDI,
    Category.UNUSUAL_SPACE,
    Category.CONTROL,
    Category.TYPOGRAPHIC,
    Category.LOOKALIKE,
    Category.TRAILING_WHITESPACE,
)


def _shown(value: float, factor: float) -> str:
    shown = value * factor
    return str(int(shown)) if float(shown).is_integer() else f"{shown:g}"


class SettingsTab(ctk.CTkFrame):
    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        settings: Settings,
        prompts: Prompts,
        on_change: Callable[[Settings], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._base = settings
        self._prompts = prompts
        self._on_change = on_change
        self._save_job: str | None = None
        self._loading = False
        self.choices: dict[str, ctk.CTkSegmentedButton] = {}
        self.numbers: dict[str, tk.StringVar] = {}
        self.wpm: dict[str, tuple[tk.StringVar, tk.StringVar]] = {}
        self.flags: dict[str, tk.BooleanVar] = {}
        self.fixes: dict[tuple[str, Category], tk.BooleanVar] = {}
        self.alarm_wav = tk.StringVar(self)
        self.alarm_wav.trace_add("write", lambda *_args: self._schedule())

        form = ctk.CTkScrollableFrame(self, corner_radius=theme.RADIUS)
        form.pack(fill="both", expand=True)
        form.grid_columnconfigure(1, weight=1)
        self._form = form
        self._row = 0

        self._section("Typing speed presets")
        for name, label in WPM_ROWS.items():
            self._wpm_row(name, label)
        self._number_row("typo_chance")
        self._choice_row("text_newline", "New line in Text fields")

        self._section("Code")
        self._choice_row("code_strategy", "Editor strategy")
        self._choice_row("indent_keys", "Type indentation as")
        self._choice_row("tab_width", "Tab width")
        self._flag_row("dismiss_autocomplete")

        self._section("Cleaning defaults (Text, Code)")
        for category in FIXABLE:
            self._fix_row(category)

        self._section("Runs")
        self._number_row("countdown_seconds")
        self._number_row("resume_delay_seconds")
        self._choice_row("between_fields", "Between fields")
        self._number_row("between_fields_seconds")
        self._flag_row("focus_loss_alert")

        self._section("Alarm")
        self._flag_row("alarm_enabled")
        self._number_row("alarm_start_percent")
        self._number_row("alarm_max_minutes")
        self._wav_row()

        self._section("Appearance")
        self._choice_row("theme", "Theme")

        ctk.CTkButton(
            self, text="Reset to defaults", command=self.reset, fg_color=theme.ERROR_COLOR
        ).pack(anchor="e", pady=(theme.PAD, 0))
        self.load(settings)

    def current(self) -> Settings:
        """The settings shown in the form; unreadable numbers keep their last value."""
        data = self._base.to_dict()
        for name, button in self.choices.items():
            data[name] = CHOICES[name][str(button.get())]
        for name, variable in self.numbers.items():
            default = getattr(self._base, name)
            try:
                value = float(variable.get()) / NUMBERS[name][1]
            except ValueError:
                continue
            data[name] = round(value) if isinstance(default, int) else value
        for name, (low, high) in self.wpm.items():
            try:
                data[name] = [float(low.get()), float(high.get())]
            except ValueError:
                continue
        for name, flag in self.flags.items():
            data[name] = bool(flag.get())
        for key in ("text_fixes", "code_fixes"):
            data[key] = [c.value for c in FIXABLE if self.fixes[(key, c)].get()]
        data["alarm_wav"] = self.alarm_wav.get().strip()
        return Settings.from_dict(data)

    def load(self, settings: Settings) -> None:
        """Show `settings` in the form without saving them again."""
        self._loading = True
        try:
            self._base = settings
            for name, button in self.choices.items():
                stored = getattr(settings, name)
                stored = stored.value if hasattr(stored, "value") else stored
                label = next(k for k, v in CHOICES[name].items() if v == stored)
                button.set(label)
            for name, variable in self.numbers.items():
                variable.set(_shown(getattr(settings, name), NUMBERS[name][1]))
            for name, (low, high) in self.wpm.items():
                pair = getattr(settings, name)
                low.set(_shown(pair[0], 1.0))
                high.set(_shown(pair[1], 1.0))
            for name, flag in self.flags.items():
                flag.set(bool(getattr(settings, name)))
            for (key, category), checked in self.fixes.items():
                checked.set(category in getattr(settings, key))
            self.alarm_wav.set(settings.alarm_wav)
        finally:
            self._loading = False

    def set_base(self, settings: Settings) -> None:
        """Adopt settings changed elsewhere (the Typer tab's timing) without redrawing."""
        self._base = settings

    def flush(self) -> None:
        """Save pending changes now."""
        if self._save_job is not None:
            self.after_cancel(self._save_job)
            self._save_job = None
        settings = self.current()
        self._base = settings
        self._on_change(settings)

    def reset(self) -> None:
        if self._prompts.confirm("Reset settings", "Reset every setting to its default?"):
            defaults = Settings()
            self.load(defaults)
            self._on_change(defaults)

    def _schedule(self) -> None:
        if self._loading:
            return
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_job = self.after(SAVE_DELAY_MS, self.flush)

    def _next_row(self) -> int:
        self._row += 1
        return self._row

    def _label(self, text: str) -> int:
        row = self._next_row()
        ctk.CTkLabel(self._form, text=text, anchor="w").grid(
            row=row, column=0, sticky="w", padx=(theme.PAD * 2, theme.PAD), pady=theme.SMALL_PAD
        )
        return row

    def _section(self, title: str) -> None:
        ctk.CTkLabel(self._form, text=title, font=theme.title_font(), anchor="w").grid(
            row=self._next_row(),
            column=0,
            columnspan=2,
            sticky="w",
            padx=theme.PAD,
            pady=(theme.PAD * 2, theme.SMALL_PAD),
        )

    def _choice_row(self, name: str, label: str) -> None:
        row = self._label(label)
        button = ctk.CTkSegmentedButton(
            self._form, values=list(CHOICES[name]), command=lambda _v: self._schedule()
        )
        button.grid(row=row, column=1, sticky="w", pady=theme.SMALL_PAD)
        self.choices[name] = button

    def _entry(self, parent: tk.Misc, variable: tk.StringVar, width: int = 80) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(parent, textvariable=variable, width=width, corner_radius=theme.RADIUS)
        variable.trace_add("write", lambda *_args: self._schedule())
        return entry

    def _number_row(self, name: str) -> None:
        row = self._label(NUMBERS[name][0])
        variable = tk.StringVar(self)
        self._entry(self._form, variable).grid(row=row, column=1, sticky="w", pady=theme.SMALL_PAD)
        self.numbers[name] = variable

    def _wpm_row(self, name: str, label: str) -> None:
        row = self._label(label)
        pair = ctk.CTkFrame(self._form, fg_color="transparent")
        pair.grid(row=row, column=1, sticky="w", pady=theme.SMALL_PAD)
        low, high = tk.StringVar(self), tk.StringVar(self)
        self._entry(pair, low, 60).pack(side="left")
        ctk.CTkLabel(pair, text="to").pack(side="left", padx=theme.SMALL_PAD)
        self._entry(pair, high, 60).pack(side="left")
        self.wpm[name] = (low, high)

    def _flag_row(self, name: str) -> None:
        variable = tk.BooleanVar(self)
        ctk.CTkCheckBox(
            self._form,
            text=FLAGS[name],
            variable=variable,
            command=self._schedule,
            corner_radius=theme.RADIUS // 2,
        ).grid(row=self._next_row(), column=0, columnspan=2, sticky="w", padx=theme.PAD * 2, pady=2)
        self.flags[name] = variable

    def _fix_row(self, category: Category) -> None:
        row = self._label(category.label)
        boxes = ctk.CTkFrame(self._form, fg_color="transparent")
        boxes.grid(row=row, column=1, sticky="w")
        for key, text in (("text_fixes", "Text"), ("code_fixes", "Code")):
            variable = tk.BooleanVar(self)
            ctk.CTkCheckBox(
                boxes,
                text=text,
                variable=variable,
                command=self._schedule,
                width=80,
                corner_radius=theme.RADIUS // 2,
            ).pack(side="left")
            self.fixes[(key, category)] = variable

    def _wav_row(self) -> None:
        row = self._label("Custom alarm sound (WAV, optional)")
        line = ctk.CTkFrame(self._form, fg_color="transparent")
        line.grid(row=row, column=1, sticky="w", pady=theme.SMALL_PAD)
        ctk.CTkEntry(line, textvariable=self.alarm_wav, width=320, corner_radius=theme.RADIUS).pack(
            side="left"
        )
        ctk.CTkButton(line, text="Browse", width=80, command=self._browse_wav).pack(
            side="left", padx=theme.SMALL_PAD
        )

    def _browse_wav(self) -> None:
        path = self._prompts.ask_open_path("Choose an alarm sound")
        if path:
            self.alarm_wav.set(path)
