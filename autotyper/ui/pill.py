"""The always-on-top progress pill shown while typing.

The app makes it focus-free on Windows (see `SystemHooks.make_no_activate`), so
its buttons can be clicked without taking focus from the target window.
"""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable

import customtkinter as ctk

from autotyper.ui import theme

_WIDTH = 560
_HEIGHT = 160
_TRANSPARENT = "#010203"


class ProgressPill(ctk.CTkToplevel):
    def __init__(
        self,
        master: ctk.CTk,
        *,
        on_stop: Callable[[], None],
        on_resume: Callable[[], None],
        on_end: Callable[[], None],
    ) -> None:
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        if sys.platform == "win32":
            self.configure(fg_color=_TRANSPARENT)
            self.attributes("-transparentcolor", _TRANSPARENT)
        x = (self.winfo_screenwidth() - _WIDTH) // 2
        self.geometry(f"{_WIDTH}x{_HEIGHT}+{max(0, x)}+12")

        frame = ctk.CTkFrame(self, corner_radius=theme.RADIUS * 2, border_width=1)
        frame.pack(fill="both", expand=True)
        self.state_label = ctk.CTkLabel(frame, text="", font=theme.title_font(), anchor="w")
        self.state_label.pack(fill="x", padx=theme.PAD * 2, pady=(theme.PAD, 0))
        self.bar = ctk.CTkProgressBar(frame, corner_radius=theme.RADIUS)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=theme.PAD * 2, pady=theme.SMALL_PAD)
        self.detail_label = ctk.CTkLabel(
            frame,
            text="",
            font=theme.small_font(),
            anchor="w",
            justify="left",
            wraplength=_WIDTH - 40,
        )
        self.detail_label.pack(fill="x", padx=theme.PAD * 2)
        self.field_label = ctk.CTkLabel(
            frame, text="", font=theme.small_font(), anchor="w", text_color=theme.MUTED_COLOR
        )
        self.field_label.pack(fill="x", padx=theme.PAD * 2)

        row = ctk.CTkFrame(frame, fg_color="transparent")
        row.pack(fill="x", padx=theme.PAD * 2, pady=(theme.SMALL_PAD, theme.PAD))
        self.stop_button = ctk.CTkButton(row, text="Stop (F9)", width=110, command=on_stop)
        self.stop_button.pack(side="left")
        self.resume_button = ctk.CTkButton(row, text="Resume (F9)", width=110, command=on_resume)
        self.resume_button.pack(side="left", padx=theme.PAD)
        self.end_button = ctk.CTkButton(
            row, text="End run (F10)", width=120, command=on_end, fg_color=theme.ERROR_COLOR
        )
        self.end_button.pack(side="right")

        self._drag_from: tuple[int, int] | None = None
        for widget in (frame, self.state_label, self.detail_label, self.field_label):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._drag)
        self.set_buttons(stop=True, resume=False)

    def show_state(self, text: str, color: tuple[str, str] | None = None) -> None:
        self.state_label.configure(text=text, text_color=color or ("gray10", "gray90"))

    def show_progress(self, fraction: float, detail: str, field_text: str) -> None:
        self.bar.set(min(1.0, max(0.0, fraction)))
        self.detail_label.configure(text=detail)
        self.field_label.configure(text=field_text)

    def set_buttons(self, *, stop: bool, resume: bool) -> None:
        self.stop_button.configure(state="normal" if stop else "disabled")
        self.resume_button.configure(state="normal" if resume else "disabled")

    def _start_drag(self, event: tk.Event[tk.Misc]) -> None:
        self._drag_from = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _drag(self, event: tk.Event[tk.Misc]) -> None:
        if self._drag_from is not None:
            x = event.x_root - self._drag_from[0]
            y = event.y_root - self._drag_from[1]
            self.geometry(f"+{x}+{y}")
