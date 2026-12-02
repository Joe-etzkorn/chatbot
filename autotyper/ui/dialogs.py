"""Dialogs: save run, hidden characters, blocking characters, help and prompts.

Dialogs report through callbacks instead of blocking, so the app and its tests
can drive them. `ModalPrompts` wraps the simple ones into blocking questions.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import filedialog
from typing import Protocol

import customtkinter as ctk

from autotyper.runner import Blocker
from autotyper.storage.history import TaskType
from autotyper.text.sanitizer import Category, Report
from autotyper.ui import theme

HELP_TEXT = """\
Getting started
  1. Paste your content into a field and choose Text or Code.
  2. Pick a speed preset, or a total time for the whole run.
  3. Press Type all, then click into the target window during the countdown.

Stop, Resume and End run
  F9 stops and resumes, F10 ends the run. Moving the mouse into the top-left
  corner of the main screen also stops typing. Typing stops by itself when
  the target window loses focus. To go back to it, use Alt+Tab or click its
  title bar: clicking inside the text would move the cursor.

  AutoTyper only sees focus on this PC (for example the AnyDesk window). It
  can't see focus changes inside the remote session.

Code: Raw or Compensate
  Compensate removes what the editor inserts by itself (auto-indent,
  auto-closed brackets and quotes). It clears everything after the cursor,
  so always start in an empty file.

  Raw types exactly what is in the field. It is exact when the editor does
  not change what you type. In VS Code, these settings make Raw exact:
    "editor.autoIndent": "none"
    "editor.autoClosingBrackets": "never"
    "editor.autoClosingQuotes": "never"
    "editor.formatOnType": false
    "editor.acceptSuggestionOnEnter": "off"
    "editor.acceptSuggestionOnCommitCharacter": false
    "editor.tabSize" and "editor.insertSpaces" matching the source

  Dismiss autocomplete presses Esc before Enter and Tab, so suggestion
  popups and inline suggestions are not accepted. Turn it off for Jupyter,
  where Esc leaves edit mode.

  Use Indent test to type a short sample and check the result.

Keyboard layout
  The keyboard layout must be the same on this PC and the remote PC.
  If the target window runs as Administrator, run AutoTyper as Administrator.
"""


class Prompts(Protocol):
    """Blocking questions the app asks; tests replace them with stubs."""

    def confirm(self, title: str, message: str) -> bool: ...

    def ask_text(self, title: str, label: str, initial: str) -> str | None: ...

    def ask_save_path(self, title: str, default_name: str) -> str | None: ...

    def ask_open_path(self, title: str) -> str | None: ...

    def show_message(self, title: str, message: str) -> None: ...


class Dialog(ctk.CTkToplevel):
    """A small window with a rounded body, centered over its parent."""

    def __init__(self, parent: tk.Misc, title: str) -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.body = ctk.CTkFrame(self, corner_radius=theme.RADIUS)
        self.body.pack(fill="both", expand=True, padx=theme.PAD, pady=theme.PAD)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.after(20, self._center)

    def cancel(self) -> None:
        self.destroy()

    def _center(self) -> None:
        if not self.winfo_exists():
            return
        parent = self.master.winfo_toplevel()
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _buttons(self) -> ctk.CTkFrame:
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", padx=theme.PAD, pady=theme.PAD)
        return row


class ConfirmDialog(Dialog):
    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        message: str,
        on_answer: Callable[[bool], None],
        *,
        yes_text: str = "Yes",
        no_text: str = "Cancel",
    ) -> None:
        super().__init__(parent, title)
        self._on_answer = on_answer
        ctk.CTkLabel(self.body, text=message, justify="left", wraplength=380).pack(
            padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.PAD), anchor="w"
        )
        row = self._buttons()
        ctk.CTkButton(row, text=no_text, command=self.cancel, fg_color="gray").pack(
            side="right", padx=theme.SMALL_PAD
        )
        ctk.CTkButton(row, text=yes_text, command=self.accept).pack(
            side="right", padx=theme.SMALL_PAD
        )

    def accept(self) -> None:
        self.destroy()
        self._on_answer(True)

    def cancel(self) -> None:
        self.destroy()
        self._on_answer(False)


class PromptDialog(Dialog):
    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        label: str,
        initial: str,
        on_answer: Callable[[str | None], None],
    ) -> None:
        super().__init__(parent, title)
        self._on_answer = on_answer
        ctk.CTkLabel(self.body, text=label).pack(
            padx=theme.PAD * 2, pady=(theme.PAD, 0), anchor="w"
        )
        self.entry = ctk.CTkEntry(self.body, width=360, corner_radius=theme.RADIUS)
        self.entry.insert(0, initial)
        self.entry.pack(padx=theme.PAD * 2, pady=theme.PAD)
        self.entry.bind("<Return>", lambda _event: self.accept())
        row = self._buttons()
        ctk.CTkButton(row, text="Cancel", command=self.cancel, fg_color="gray").pack(
            side="right", padx=theme.SMALL_PAD
        )
        ctk.CTkButton(row, text="OK", command=self.accept).pack(side="right", padx=theme.SMALL_PAD)
        self.after(50, self.entry.focus_set)

    def accept(self) -> None:
        value = str(self.entry.get()).strip()
        self.destroy()
        self._on_answer(value or None)

    def cancel(self) -> None:
        self.destroy()
        self._on_answer(None)


class MessageDialog(Dialog):
    def __init__(self, parent: tk.Misc, title: str, message: str) -> None:
        super().__init__(parent, title)
        ctk.CTkLabel(self.body, text=message, justify="left", wraplength=420).pack(
            padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.PAD), anchor="w"
        )
        row = self._buttons()
        ctk.CTkButton(row, text="OK", command=self.cancel).pack(side="right", padx=theme.SMALL_PAD)


class ModalPrompts:
    """`Prompts` shown as modal dialogs over `parent`."""

    def __init__(self, parent: tk.Misc) -> None:
        self._parent = parent

    def confirm(self, title: str, message: str) -> bool:
        answer: list[bool] = [False]
        dialog = ConfirmDialog(
            self._parent, title, message, lambda value: answer.__setitem__(0, value)
        )
        self._wait(dialog)
        return answer[0]

    def ask_text(self, title: str, label: str, initial: str) -> str | None:
        answer: list[str | None] = [None]
        dialog = PromptDialog(
            self._parent, title, label, initial, lambda value: answer.__setitem__(0, value)
        )
        self._wait(dialog)
        return answer[0]

    def ask_save_path(self, title: str, default_name: str) -> str | None:
        path = filedialog.asksaveasfilename(
            parent=self._parent,
            title=title,
            initialfile=default_name,
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")],
        )
        return str(path) or None

    def ask_open_path(self, title: str) -> str | None:
        path = filedialog.askopenfilename(
            parent=self._parent, title=title, filetypes=[("WAV sounds", "*.wav")]
        )
        return str(path) or None

    def show_message(self, title: str, message: str) -> None:
        self._wait(MessageDialog(self._parent, title, message))

    @staticmethod
    def _wait(dialog: Dialog) -> None:
        dialog.grab_set()
        dialog.wait_window()


class SaveDialog(Dialog):
    """Asks for a title, task type and notes after a run."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        default_title: str,
        task_type: TaskType,
        partial: bool,
        on_save: Callable[[str, TaskType, str], None],
        on_discard: Callable[[], None],
        on_stop_alarm: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, "Save run")
        self._on_save = on_save
        self._on_discard = on_discard
        heading = "Save what was typed so far?" if partial else "Save this run to the history?"
        self.heading = ctk.CTkLabel(self.body, text=heading, font=theme.title_font())
        self.heading.pack(padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.PAD), anchor="w")
        if on_stop_alarm is not None:
            self.alarm_button = ctk.CTkButton(
                self.body,
                text="Stop alarm",
                command=self._stop_alarm(on_stop_alarm),
                fg_color=theme.ERROR_COLOR,
            )
            self.alarm_button.pack(padx=theme.PAD * 2, pady=theme.SMALL_PAD, fill="x")

        ctk.CTkLabel(self.body, text="Title").pack(padx=theme.PAD * 2, anchor="w")
        self.title_entry = ctk.CTkEntry(self.body, width=420, corner_radius=theme.RADIUS)
        self.title_entry.insert(0, default_title)
        self.title_entry.pack(padx=theme.PAD * 2, pady=(0, theme.PAD))
        self.title_entry.bind("<KeyRelease>", lambda _event: self._validate())

        ctk.CTkLabel(self.body, text="Task type").pack(padx=theme.PAD * 2, anchor="w")
        self.task_type = ctk.CTkSegmentedButton(
            self.body, values=[t.value.capitalize() for t in TaskType]
        )
        self.task_type.set(task_type.value.capitalize())
        self.task_type.pack(padx=theme.PAD * 2, pady=(0, theme.PAD), anchor="w")

        ctk.CTkLabel(self.body, text="Notes (optional)").pack(padx=theme.PAD * 2, anchor="w")
        self.notes = ctk.CTkTextbox(self.body, width=420, height=80, corner_radius=theme.RADIUS)
        self.notes.pack(padx=theme.PAD * 2, pady=(0, theme.PAD))

        row = self._buttons()
        ctk.CTkButton(row, text="Don't save", command=self.discard, fg_color="gray").pack(
            side="right", padx=theme.SMALL_PAD
        )
        self.save_button = ctk.CTkButton(row, text="Save", command=self.save)
        self.save_button.pack(side="right", padx=theme.SMALL_PAD)
        self._validate()

    def set_title(self, title: str) -> None:
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, title)
        self._validate()

    def save(self) -> None:
        title = str(self.title_entry.get()).strip()
        if not title:
            return
        task_type = TaskType(str(self.task_type.get()).lower())
        notes = str(self.notes.get("1.0", "end-1c")).strip()
        self.destroy()
        self._on_save(title, task_type, notes)

    def discard(self) -> None:
        self.destroy()
        self._on_discard()

    def cancel(self) -> None:
        self.discard()

    def _validate(self) -> None:
        state = "normal" if str(self.title_entry.get()).strip() else "disabled"
        self.save_button.configure(state=state)

    def _stop_alarm(self, stop: Callable[[], None]) -> Callable[[], None]:
        def handler() -> None:
            stop()
            self.alarm_button.configure(state="disabled", text="Alarm stopped")

        return handler


class HiddenCharsDialog(Dialog):
    """Lists a field's findings and cleans the selected categories."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        field_name: str,
        report: Report,
        selected: frozenset[Category],
        on_clean: Callable[[frozenset[Category]], None],
    ) -> None:
        super().__init__(parent, f"Hidden characters: {field_name}")
        self._on_clean = on_clean
        counts = report.counts()
        fixable = {f.category for f in report.findings if f.replacement is not None}
        ctk.CTkLabel(self.body, text="Choose what to clean", font=theme.title_font()).pack(
            padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.SMALL_PAD), anchor="w"
        )
        self.choices: dict[Category, tk.BooleanVar] = {}
        for category in Category:
            if not counts[category]:
                continue
            variable = tk.BooleanVar(self, value=category in selected and category in fixable)
            box = ctk.CTkCheckBox(
                self.body,
                text=f"{category.label} ({counts[category]})",
                variable=variable,
                corner_radius=theme.RADIUS // 2,
            )
            if category not in fixable:
                box.configure(
                    state="disabled", text=f"{category.label} ({counts[category]}), flag only"
                )
            box.pack(padx=theme.PAD * 2, pady=2, anchor="w")
            self.choices[category] = variable

        listing = ctk.CTkTextbox(self.body, width=520, height=180, corner_radius=theme.RADIUS)
        listing.insert(
            "1.0",
            "\n".join(
                f"Line {f.line}, column {f.column}: {f.description} ({f.category.label})"
                for f in report.findings
            ),
        )
        listing.configure(state="disabled")
        listing.pack(padx=theme.PAD * 2, pady=theme.PAD)

        row = self._buttons()
        ctk.CTkButton(row, text="Close", command=self.cancel, fg_color="gray").pack(
            side="right", padx=theme.SMALL_PAD
        )
        self.clean_button = ctk.CTkButton(row, text="Clean selected", command=self.clean)
        self.clean_button.pack(side="right", padx=theme.SMALL_PAD)

    def clean(self) -> None:
        chosen = frozenset(category for category, var in self.choices.items() if var.get())
        self.destroy()
        if chosen:
            self._on_clean(chosen)


class BlockingDialog(Dialog):
    """Characters the keyboard can't type: replace, remove or cancel."""

    REPLACE = "replace"
    REMOVE = "remove"

    def __init__(
        self,
        parent: tk.Misc,
        *,
        blockers: Sequence[Blocker],
        on_choice: Callable[[str | None], None],
    ) -> None:
        super().__init__(parent, "Characters that can't be typed")
        self._on_choice = on_choice
        ctk.CTkLabel(
            self.body,
            text=(
                "The current keyboard layout can't type these characters, so typing can't "
                "start. Replace them with the closest typeable text, or remove them."
            ),
            justify="left",
            wraplength=500,
        ).pack(padx=theme.PAD * 2, pady=(theme.PAD * 2, theme.PAD), anchor="w")
        listing = ctk.CTkTextbox(self.body, width=520, height=160, corner_radius=theme.RADIUS)
        listing.insert(
            "1.0",
            "\n".join(
                f"{b.field_name}, line {b.finding.line}, column {b.finding.column}: "
                f"{b.finding.description}"
                for b in blockers
            ),
        )
        listing.configure(state="disabled")
        listing.pack(padx=theme.PAD * 2, pady=theme.PAD)
        row = self._buttons()
        ctk.CTkButton(row, text="Cancel", command=self.cancel, fg_color="gray").pack(
            side="right", padx=theme.SMALL_PAD
        )
        ctk.CTkButton(row, text="Remove", command=lambda: self.choose(self.REMOVE)).pack(
            side="right", padx=theme.SMALL_PAD
        )
        ctk.CTkButton(row, text="Replace", command=lambda: self.choose(self.REPLACE)).pack(
            side="right", padx=theme.SMALL_PAD
        )

    def choose(self, choice: str) -> None:
        self.destroy()
        self._on_choice(choice)

    def cancel(self) -> None:
        self.destroy()
        self._on_choice(None)


class HelpDialog(Dialog):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, "AutoTyper help")
        text = ctk.CTkTextbox(
            self.body, width=620, height=460, corner_radius=theme.RADIUS, font=theme.mono_font()
        )
        text.insert("1.0", HELP_TEXT)
        text.configure(state="disabled")
        text.pack(padx=theme.PAD, pady=theme.PAD)
        row = self._buttons()
        ctk.CTkButton(row, text="Close", command=self.cancel).pack(
            side="right", padx=theme.SMALL_PAD
        )
