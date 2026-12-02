"""Run history in SQLite: save, search, rename, duplicate, delete and export."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from autotyper.engine.pacing import TimingMode
from autotyper.engine.session import ContentMode, SessionState, SessionSummary
from autotyper.storage.settings import app_data_dir

HISTORY_FILE = "history.db"
_SCHEMA_VERSION = 1
_TITLE_LENGTH = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    task_type TEXT NOT NULL,
    notes TEXT NOT NULL,
    timing_mode TEXT NOT NULL,
    timing_value TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    active_seconds REAL NOT NULL,
    chars INTEGER NOT NULL,
    wpm REAL,
    stops INTEGER NOT NULL,
    status TEXT NOT NULL,
    hidden_summary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_fields (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    mode TEXT NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (run_id, position)
);
CREATE INDEX IF NOT EXISTS runs_started_at ON runs(started_at);
"""


class TaskType(Enum):
    TEXT = "text"
    CODE = "code"
    MIXED = "mixed"


class RunStatus(Enum):
    COMPLETED = "completed"
    ENDED_EARLY = "ended_early"


@dataclass(frozen=True)
class SavedField:
    name: str
    mode: ContentMode
    content: str


@dataclass(frozen=True)
class HistoryEntry:
    title: str
    task_type: TaskType
    fields: tuple[SavedField, ...]
    timing_mode: TimingMode
    timing_value: str
    started_at: datetime
    ended_at: datetime
    active_seconds: float
    chars: int
    wpm: float | None
    stops: int
    status: RunStatus
    notes: str = ""
    hidden_summary: dict[str, int] = field(default_factory=dict)
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "task_type": self.task_type.value,
            "notes": self.notes,
            "fields": [
                {"name": f.name, "mode": f.mode.value, "content": f.content} for f in self.fields
            ],
            "timing_mode": self.timing_mode.value,
            "timing_value": self.timing_value,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat(),
            "active_seconds": self.active_seconds,
            "chars": self.chars,
            "wpm": self.wpm,
            "stops": self.stops,
            "status": self.status.value,
            "hidden_summary": dict(self.hidden_summary),
        }


@dataclass(frozen=True)
class HistoryQuery:
    """Search text matches titles and field contents, case-insensitively."""

    text: str = ""
    task_type: TaskType | None = None
    since: date | None = None
    until: date | None = None
    newest_first: bool = True


def task_type_for(modes: Iterable[ContentMode]) -> TaskType:
    kinds = set(modes)
    if kinds == {ContentMode.CODE}:
        return TaskType.CODE
    if ContentMode.CODE in kinds:
        return TaskType.MIXED
    return TaskType.TEXT


def default_title(contents: Iterable[str], when: datetime) -> str:
    """First non-empty line of the content, shortened, plus the date."""
    stamp = when.strftime("%Y-%m-%d %H:%M")
    for content in contents:
        for line in content.splitlines():
            line = line.strip()
            if line:
                if len(line) > _TITLE_LENGTH:
                    line = line[: _TITLE_LENGTH - 3].rstrip() + "..."
                return f"{line} ({stamp})"
    return f"Untitled ({stamp})"


def entry_from_summary(
    summary: SessionSummary,
    *,
    title: str,
    task_type: TaskType,
    timing_mode: TimingMode,
    timing_value: str,
    notes: str = "",
    hidden_summary: dict[str, int] | None = None,
) -> HistoryEntry:
    """A history entry for a finished or ended run; stores what was typed."""
    return HistoryEntry(
        title=title,
        task_type=task_type,
        fields=tuple(
            SavedField(result.field.name, result.field.mode, result.typed)
            for result in summary.results
        ),
        timing_mode=timing_mode,
        timing_value=timing_value,
        started_at=summary.started_at,
        ended_at=summary.ended_at,
        active_seconds=summary.active_seconds,
        chars=summary.chars_typed,
        wpm=summary.wpm,
        stops=summary.stops,
        status=(
            RunStatus.COMPLETED if summary.state is SessionState.FINISHED else RunStatus.ENDED_EARLY
        ),
        notes=notes,
        hidden_summary=dict(hidden_summary or {}),
    )


class HistoryStore:
    """SQLite-backed history. Use from one thread; pass ":memory:" for tests."""

    def __init__(self, path: Path | str | None = None) -> None:
        target = path if path is not None else app_data_dir() / HISTORY_FILE
        if isinstance(target, Path):
            target.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(target))
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        with self._db:
            self._db.executescript(_SCHEMA)
            self._db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

    def close(self) -> None:
        self._db.close()

    def add(self, entry: HistoryEntry) -> int:
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO runs (title, task_type, notes, timing_mode, timing_value, "
                "started_at, ended_at, active_seconds, chars, wpm, stops, status, hidden_summary) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.title,
                    entry.task_type.value,
                    entry.notes,
                    entry.timing_mode.value,
                    entry.timing_value,
                    entry.started_at.isoformat(),
                    entry.ended_at.isoformat(),
                    entry.active_seconds,
                    entry.chars,
                    entry.wpm,
                    entry.stops,
                    entry.status.value,
                    json.dumps(entry.hidden_summary, sort_keys=True),
                ),
            )
            run_id = cursor.lastrowid
            if run_id is None:
                raise sqlite3.DatabaseError("The new history entry has no id.")
            self._db.executemany(
                "INSERT INTO run_fields (run_id, position, name, mode, content) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (run_id, position, f.name, f.mode.value, f.content)
                    for position, f in enumerate(entry.fields)
                ],
            )
        return run_id

    def get(self, run_id: int) -> HistoryEntry | None:
        row = self._db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return None if row is None else self._entry(row)

    def search(self, query: HistoryQuery | None = None) -> list[HistoryEntry]:
        query = query or HistoryQuery()
        clauses: list[str] = []
        params: list[Any] = []
        if query.text:
            pattern = "%" + _escape_like(query.text) + "%"
            clauses.append(
                "(title LIKE ? ESCAPE '\\' OR id IN "
                "(SELECT run_id FROM run_fields WHERE content LIKE ? ESCAPE '\\'))"
            )
            params += [pattern, pattern]
        if query.task_type is not None:
            clauses.append("task_type = ?")
            params.append(query.task_type.value)
        if query.since is not None:
            clauses.append("started_at >= ?")
            params.append(query.since.isoformat())
        if query.until is not None:
            clauses.append("started_at < ?")
            params.append((query.until + timedelta(days=1)).isoformat())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "DESC" if query.newest_first else "ASC"
        rows = self._db.execute(
            f"SELECT * FROM runs {where} ORDER BY started_at {order}, id {order}", params
        ).fetchall()
        return [self._entry(row) for row in rows]

    def rename(self, run_id: int, title: str) -> None:
        with self._db:
            self._db.execute("UPDATE runs SET title = ? WHERE id = ?", (title, run_id))

    def duplicate(self, run_id: int) -> int:
        entry = self.get(run_id)
        if entry is None:
            raise KeyError(run_id)
        return self.add(replace(entry, id=None, title=f"{entry.title} (copy)"))

    def delete(self, run_id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM runs WHERE id = ?", (run_id,))

    def export_json(self, run_ids: Sequence[int] | None = None) -> str:
        if run_ids is None:
            entries = self.search(HistoryQuery(newest_first=False))
        else:
            entries = [entry for run_id in run_ids if (entry := self.get(run_id)) is not None]
        return json.dumps([entry.to_dict() for entry in entries], indent=2)

    def _entry(self, row: sqlite3.Row) -> HistoryEntry:
        field_rows = self._db.execute(
            "SELECT name, mode, content FROM run_fields WHERE run_id = ? ORDER BY position",
            (row["id"],),
        ).fetchall()
        return HistoryEntry(
            id=row["id"],
            title=row["title"],
            task_type=TaskType(row["task_type"]),
            notes=row["notes"],
            fields=tuple(
                SavedField(f["name"], ContentMode(f["mode"]), f["content"]) for f in field_rows
            ),
            timing_mode=TimingMode(row["timing_mode"]),
            timing_value=row["timing_value"],
            started_at=datetime.fromisoformat(row["started_at"]),
            ended_at=datetime.fromisoformat(row["ended_at"]),
            active_seconds=row["active_seconds"],
            chars=row["chars"],
            wpm=row["wpm"],
            stops=row["stops"],
            status=RunStatus(row["status"]),
            hidden_summary=json.loads(row["hidden_summary"]),
        )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
