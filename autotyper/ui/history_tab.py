"""History tab: search, filter and manage saved runs."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import customtkinter as ctk

from autotyper.engine.pacing import TimingMode
from autotyper.runner import format_duration
from autotyper.storage.history import HistoryEntry, HistoryQuery, HistoryStore, TaskType
from autotyper.ui import theme
from autotyper.ui.dialogs import Prompts

ALL_TYPES = "All types"
NEWEST = "Newest first"
OLDEST = "Oldest first"
_SEARCH_DELAY_MS = 300
_DOT = " \u00b7 "


def describe_entry(entry: HistoryEntry) -> str:
    """The read-only detail view of a saved run."""
    if entry.timing_mode is TimingMode.SPEED:
        timing = f"speed preset {entry.timing_value}"
    else:
        timing = f"total time {format_duration(float(entry.timing_value))}"
    hidden = ", ".join(
        f"{count} {name.replace('_', ' ')}" for name, count in entry.hidden_summary.items()
    )
    wpm = f"{entry.wpm:.0f} WPM" if entry.wpm is not None else "no WPM"
    lines = [
        entry.title,
        "",
        f"Type: {entry.task_type.value}{_DOT}Status: {entry.status.value.replace('_', ' ')}"
        f"{_DOT}Timing: {timing}",
        f"Started {entry.started_at:%Y-%m-%d %H:%M}{_DOT}ended {entry.ended_at:%Y-%m-%d %H:%M}"
        f"{_DOT}typing time {format_duration(entry.active_seconds)}",
        f"{entry.chars:,} characters{_DOT}{wpm}{_DOT}{entry.stops} "
        f"{'stop' if entry.stops == 1 else 'stops'}",
        f"Hidden characters found: {hidden or 'none'}",
    ]
    if entry.notes:
        lines += ["", "Notes:", entry.notes]
    for number, item in enumerate(entry.fields, start=1):
        lines += ["", f"--- Field {number}: {item.name} ({item.mode.value}) ---", item.content]
    return "\n".join(lines)


def parse_date(value: str) -> date | None:
    """A YYYY-MM-DD date, or None when blank. Raises ValueError for other text."""
    value = value.strip()
    return date.fromisoformat(value) if value else None


class HistoryTab(ctk.CTkFrame):
    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        store: HistoryStore,
        prompts: Prompts,
        on_load: Callable[[HistoryEntry], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._store = store
        self._prompts = prompts
        self._on_load = on_load
        self._search_job: str | None = None
        self.entries: list[HistoryEntry] = []
        self.selected: HistoryEntry | None = None
        self._rows: list[ctk.CTkFrame] = []

        filters = ctk.CTkFrame(self, corner_radius=theme.RADIUS)
        filters.pack(fill="x", pady=(0, theme.PAD))
        # Entries without a textvariable, so CustomTkinter shows their placeholders.
        self.search_entry = ctk.CTkEntry(
            filters,
            width=260,
            placeholder_text="Search titles and content",
            corner_radius=theme.RADIUS,
        )
        self.search_entry.pack(side="left", padx=theme.PAD, pady=theme.PAD)
        self.search_entry.bind("<KeyRelease>", lambda _event: self._schedule_refresh())
        self.type_filter = ctk.CTkOptionMenu(
            filters,
            values=[ALL_TYPES] + [t.value.capitalize() for t in TaskType],
            command=lambda _v: self.refresh(),
            corner_radius=theme.RADIUS,
        )
        self.type_filter.pack(side="left", padx=theme.SMALL_PAD)
        self.date_entries: list[ctk.CTkEntry] = []
        for hint in ("From YYYY-MM-DD", "To YYYY-MM-DD"):
            entry = ctk.CTkEntry(
                filters, width=130, placeholder_text=hint, corner_radius=theme.RADIUS
            )
            entry.pack(side="left", padx=theme.SMALL_PAD)
            entry.bind("<KeyRelease>", lambda _event: self._schedule_refresh())
            self.date_entries.append(entry)
        self.sort = ctk.CTkOptionMenu(
            filters,
            values=[NEWEST, OLDEST],
            command=lambda _v: self.refresh(),
            corner_radius=theme.RADIUS,
        )
        self.sort.pack(side="left", padx=theme.SMALL_PAD)
        ctk.CTkButton(filters, text="Export JSON", command=self.export, width=110).pack(
            side="right", padx=theme.PAD
        )

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self.list_frame = ctk.CTkScrollableFrame(body, width=330, corner_radius=theme.RADIUS)
        self.list_frame.grid(row=0, column=0, sticky="nsw", padx=(0, theme.PAD))
        detail = ctk.CTkFrame(body, corner_radius=theme.RADIUS)
        detail.grid(row=0, column=1, sticky="nsew")
        self.detail = ctk.CTkTextbox(detail, corner_radius=theme.RADIUS, wrap="word")
        self.detail.pack(fill="both", expand=True, padx=theme.PAD, pady=theme.PAD)
        actions = ctk.CTkFrame(detail, fg_color="transparent")
        actions.pack(fill="x", padx=theme.PAD, pady=(0, theme.PAD))
        self.action_buttons = [
            ctk.CTkButton(actions, text="Load into Typer", command=self.load_selected),
            ctk.CTkButton(actions, text="Duplicate", command=self.duplicate_selected),
            ctk.CTkButton(actions, text="Rename", command=self.rename_selected),
            ctk.CTkButton(
                actions, text="Delete", command=self.delete_selected, fg_color=theme.ERROR_COLOR
            ),
        ]
        for button in self.action_buttons:
            button.pack(side="left", padx=theme.SMALL_PAD)
        self.status = ctk.CTkLabel(actions, text="", text_color=theme.MUTED_COLOR)
        self.status.pack(side="right", padx=theme.SMALL_PAD)
        self.refresh()

    def query(self) -> HistoryQuery:
        dates: list[date | None] = []
        for entry in self.date_entries:
            try:
                dates.append(parse_date(str(entry.get())))
                entry.configure(border_color=("#979DA2", "#565B5E"))
            except ValueError:
                dates.append(None)
                entry.configure(border_color=theme.ERROR_COLOR)
        chosen = str(self.type_filter.get())
        return HistoryQuery(
            text=str(self.search_entry.get()).strip(),
            task_type=None if chosen == ALL_TYPES else TaskType(chosen.lower()),
            since=dates[0],
            until=dates[1],
            newest_first=str(self.sort.get()) == NEWEST,
        )

    def refresh(self, select_id: int | None = None) -> None:
        self._search_job = None
        keep = select_id if select_id is not None else (self.selected.id if self.selected else None)
        self.entries = self._store.search(self.query())
        for row in self._rows:
            row.destroy()
        self._rows = []
        for entry in self.entries:
            wpm = f"{entry.wpm:.0f} WPM" if entry.wpm is not None else "no WPM"
            row = ctk.CTkFrame(self.list_frame, corner_radius=theme.RADIUS, fg_color="transparent")
            title = ctk.CTkLabel(row, text=entry.title, anchor="w", font=theme.title_font())
            meta = ctk.CTkLabel(
                row,
                text=f"{entry.started_at:%Y-%m-%d %H:%M}{_DOT}{entry.task_type.value}{_DOT}{wpm}",
                anchor="w",
                font=theme.small_font(),
                text_color=theme.MUTED_COLOR,
            )
            title.pack(fill="x", padx=theme.PAD, pady=(theme.SMALL_PAD, 0))
            meta.pack(fill="x", padx=theme.PAD, pady=(0, theme.SMALL_PAD))
            for widget in (row, title, meta):
                widget.bind("<Button-1>", lambda _event, run_id=entry.id: self.select(run_id))
            row.pack(fill="x", pady=2)
            self._rows.append(row)
        self.select(keep if any(e.id == keep for e in self.entries) else None)

    def select(self, run_id: int | None) -> None:
        self.selected = next((e for e in self.entries if e.id == run_id), None)
        for entry, row in zip(self.entries, self._rows, strict=True):
            chosen = self.selected is not None and entry.id == self.selected.id
            row.configure(fg_color=theme.SELECTED_COLOR if chosen else "transparent")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if self.selected is not None:
            self.detail.insert("1.0", describe_entry(self.selected))
        elif self.entries:
            self.detail.insert("1.0", "Choose a run to see its details.")
        else:
            self.detail.insert("1.0", "No saved runs match.")
        self.detail.configure(state="disabled")
        state = "normal" if self.selected is not None else "disabled"
        for button in self.action_buttons:
            button.configure(state=state)

    def load_selected(self) -> None:
        if self.selected is not None:
            self._on_load(self.selected)

    def duplicate_selected(self) -> None:
        if self.selected is not None and self.selected.id is not None:
            self.refresh(select_id=self._store.duplicate(self.selected.id))

    def rename_selected(self) -> None:
        entry = self.selected
        if entry is None or entry.id is None:
            return
        title = self._prompts.ask_text("Rename run", "New title", entry.title)
        if title:
            self._store.rename(entry.id, title)
            self.refresh(select_id=entry.id)

    def delete_selected(self) -> None:
        entry = self.selected
        if entry is None or entry.id is None:
            return
        if self._prompts.confirm("Delete run", f'Delete "{entry.title}"? This can\'t be undone.'):
            self._store.delete(entry.id)
            self.selected = None
            self.refresh()

    def export(self) -> None:
        ids = [e.id for e in self.entries if e.id is not None]
        if not ids:
            self.status.configure(text="Nothing to export.")
            return
        path = self._prompts.ask_save_path("Export history", "autotyper-history.json")
        if not path:
            return
        try:
            Path(path).write_text(self._store.export_json(ids), encoding="utf-8")
        except OSError as exc:
            self._prompts.show_message("Export failed", str(exc))
            return
        self.status.configure(text=f"Exported {len(ids)} runs.")

    def _schedule_refresh(self) -> None:
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(_SEARCH_DELAY_MS, self.refresh)
