"""One field on the Typer tab: name, Text/Code, editor, hidden-character check."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

import customtkinter as ctk

from autotyper.engine.session import ContentMode
from autotyper.runner import FieldDraft
from autotyper.text.sanitizer import Category, Report
from autotyper.ui import theme

CHECK_DELAY_MS = 400
_MODE_LABELS = {ContentMode.TEXT: "Text", ContentMode.CODE: "Code"}
_LABEL_MODES = {label: mode for mode, label in _MODE_LABELS.items()}
_UP = "\u2191"
_DOWN = "\u2193"
_REMOVE = "\u2715"


def badge_text(report: Report) -> tuple[str, tuple[str, str]]:
    """Short summary of a check and its color."""
    if report.is_clean:
        return "No hidden characters", theme.OK_COLOR
    blocking = sum(1 for f in report.findings if f.blocks)
    if blocking:
        return f"{blocking} can't be typed", theme.ERROR_COLOR
    return f"{len(report.findings)} found", theme.WARNING_COLOR


def changes_text(changes: Counter[Category]) -> str:
    parts = [f"{count} {category.label.lower()}" for category, count in changes.items()]
    return "Cleaned: " + ", ".join(parts) if parts else "Nothing to clean"


class FieldCard(ctk.CTkFrame):
    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        name: str,
        text: str,
        mode: ContentMode,
        tab_width: int,
        checker: Callable[[str, ContentMode], Report],
        on_move: Callable[[FieldCard, int], None],
        on_remove: Callable[[FieldCard], None],
        on_type: Callable[[FieldCard], None],
        on_clean: Callable[[FieldCard], None],
        on_change: Callable[[], None],
    ) -> None:
        super().__init__(master, corner_radius=theme.RADIUS, border_width=1)
        self._checker = checker
        self._on_change = on_change
        self._tab_width = tab_width
        self._report: Report | None = None
        self._check_job: str | None = None
        self._before_clean: str | None = None
        self._cleaned_text: str | None = None
        self._show_whitespace = False
        self._mode = mode

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, theme.SMALL_PAD))
        self.name_entry = ctk.CTkEntry(header, width=170, corner_radius=theme.RADIUS)
        self.name_entry.insert(0, name)
        self.name_entry.pack(side="left")
        self.mode_switch = ctk.CTkSegmentedButton(
            header, values=list(_MODE_LABELS.values()), command=self._mode_chosen
        )
        self.mode_switch.set(_MODE_LABELS[mode])
        self.mode_switch.pack(side="left", padx=theme.PAD)
        self.count_label = ctk.CTkLabel(header, text="", text_color=theme.MUTED_COLOR)
        self.count_label.pack(side="left", padx=theme.SMALL_PAD)
        self.badge = ctk.CTkLabel(header, text="")
        self.badge.pack(side="left", padx=theme.SMALL_PAD)

        for text_, command, width in (
            (_REMOVE, lambda: on_remove(self), 32),
            (_DOWN, lambda: on_move(self, 1), 32),
            (_UP, lambda: on_move(self, -1), 32),
            ("Type this field", lambda: on_type(self), 110),
            ("Clean", lambda: on_clean(self), 70),
            ("Check", self.check_now, 70),
        ):
            ctk.CTkButton(header, text=text_, width=width, command=command).pack(
                side="right", padx=2
            )

        self.textbox = ctk.CTkTextbox(
            self, height=160, corner_radius=theme.RADIUS, undo=True, autoseparators=True
        )
        self.textbox.pack(fill="both", expand=True, padx=theme.PAD, pady=theme.SMALL_PAD)
        self.textbox.tag_config("hidden", background=theme.HIDDEN_HIGHLIGHT)
        self.textbox.tag_config("blocking", background=theme.BLOCKING_HIGHLIGHT)
        self.textbox.tag_config("space", background=theme.SPACE_HIGHLIGHT)
        self.textbox.tag_config("tab", background=theme.TAB_HIGHLIGHT)
        self.textbox.bind("<<Modified>>", self._modified)

        self.clean_row = ctk.CTkFrame(self, fg_color="transparent")
        self.clean_label = ctk.CTkLabel(self.clean_row, text="", text_color=theme.MUTED_COLOR)
        self.clean_label.pack(side="left")
        self.undo_button = ctk.CTkButton(
            self.clean_row, text="Undo clean", width=100, command=self.undo_clean
        )
        self.undo_button.pack(side="left", padx=theme.PAD)

        self._apply_mode_look()
        self.set_text(text)

    @property
    def name(self) -> str:
        return str(self.name_entry.get()).strip() or "Untitled field"

    @property
    def mode(self) -> ContentMode:
        return self._mode

    @property
    def text(self) -> str:
        return str(self.textbox.get("1.0", "end-1c"))

    @property
    def report(self) -> Report | None:
        return self._report

    def draft(self) -> FieldDraft:
        return FieldDraft(self.name, self.text, self.mode)

    def set_name(self, name: str) -> None:
        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, name)

    def set_text(self, text: str) -> None:
        self.textbox.edit_separator()
        self.textbox.delete("1.0", "end")
        self.textbox.insert("1.0", text)
        self.textbox.edit_separator()
        self.check_now()

    def set_mode(self, mode: ContentMode) -> None:
        self.mode_switch.set(_MODE_LABELS[mode])
        self._mode_chosen(_MODE_LABELS[mode])

    def set_tab_width(self, width: int) -> None:
        self._tab_width = width
        self._apply_mode_look()

    def set_show_whitespace(self, show: bool) -> None:
        self._show_whitespace = show
        self._paint_whitespace()

    def check_now(self) -> Report:
        """Scan the text, update the badge and highlight what was found."""
        if self._check_job is not None:
            self.after_cancel(self._check_job)
            self._check_job = None
        text = self.text
        report = self._checker(text, self.mode)
        self._report = report
        message, color = badge_text(report)
        self.badge.configure(text=message, text_color=color)
        lines = text.count("\n") + 1 if text else 0
        self.count_label.configure(text=f"{len(text):,} chars, {lines:,} lines")
        self.textbox.tag_remove("hidden", "1.0", "end")
        self.textbox.tag_remove("blocking", "1.0", "end")
        for finding in report.findings:
            start = f"{finding.line}.{finding.column - 1}"
            end = f"{start}+{finding.end - finding.start}c"
            self.textbox.tag_add("blocking" if finding.blocks else "hidden", start, end)
        self._paint_whitespace()
        return report

    def apply_clean(self, text: str, changes: Counter[Category]) -> None:
        """Replace the text with its cleaned version; Undo clean restores it."""
        self._before_clean = self.text
        self._cleaned_text = text
        self.set_text(text)
        self.clean_label.configure(text=changes_text(changes))
        self.clean_row.pack(fill="x", padx=theme.PAD, pady=(0, theme.PAD))

    def undo_clean(self) -> None:
        if self._before_clean is not None:
            before = self._before_clean
            self._forget_clean()
            self.set_text(before)
        self.clean_row.pack_forget()

    @property
    def can_undo_clean(self) -> bool:
        return self._before_clean is not None

    def _forget_clean(self) -> None:
        self._before_clean = None
        self._cleaned_text = None

    def _mode_chosen(self, label: str) -> None:
        self._mode = _LABEL_MODES[label]
        self._apply_mode_look()
        self.check_now()
        self._on_change()

    def _apply_mode_look(self) -> None:
        code = self._mode is ContentMode.CODE
        font = theme.mono_font() if code else theme.text_font()
        self.textbox.configure(
            font=font,
            wrap="none" if code else "word",
            tabs=(font.measure(" " * self._tab_width),),
        )

    def _modified(self, _event: object = None) -> None:
        if not self.textbox.edit_modified():
            return
        self.textbox.edit_modified(False)
        if self._before_clean is not None and self.text != self._cleaned_text:
            self.clean_row.pack_forget()
            self._forget_clean()
        if self._check_job is not None:
            self.after_cancel(self._check_job)
        self._check_job = self.after(CHECK_DELAY_MS, self.check_now)
        self._on_change()

    def _paint_whitespace(self) -> None:
        self.textbox.tag_remove("space", "1.0", "end")
        self.textbox.tag_remove("tab", "1.0", "end")
        if not self._show_whitespace:
            return
        for number, line in enumerate(self.text.split("\n"), start=1):
            for column, char in enumerate(line):
                if char == " ":
                    self.textbox.tag_add("space", f"{number}.{column}")
                elif char == "\t":
                    self.textbox.tag_add("tab", f"{number}.{column}")
