import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from autotyper.engine.pacing import TimingMode
from autotyper.engine.session import (
    ContentMode,
    Field,
    FieldResult,
    SessionState,
    SessionSummary,
)
from autotyper.storage.history import (
    HistoryEntry,
    HistoryQuery,
    HistoryStore,
    RunStatus,
    SavedField,
    TaskType,
    default_title,
    entry_from_summary,
    task_type_for,
)

START = datetime(2026, 11, 20, 9, 30)


def make_entry(
    title: str = "Weekly report",
    *,
    content: str = "Revenue grew this quarter.",
    task_type: TaskType = TaskType.TEXT,
    days: int = 0,
) -> HistoryEntry:
    started = START + timedelta(days=days)
    return HistoryEntry(
        title=title,
        task_type=task_type,
        fields=(
            SavedField("Intro", ContentMode.TEXT, content),
            SavedField("Snippet", ContentMode.CODE, "print('hi')\n"),
        ),
        timing_mode=TimingMode.TOTAL_TIME,
        timing_value="1800",
        started_at=started,
        ended_at=started + timedelta(minutes=31),
        active_seconds=1795.5,
        chars=42,
        wpm=1.4,
        stops=2,
        status=RunStatus.COMPLETED,
        notes="sent to the team",
        hidden_summary={"invisible": 3},
    )


@pytest.fixture
def store() -> Iterator[HistoryStore]:
    history = HistoryStore(":memory:")
    yield history
    history.close()


def test_add_and_get_round_trip(store: HistoryStore) -> None:
    entry = make_entry()
    run_id = store.add(entry)
    loaded = store.get(run_id)
    assert loaded is not None
    assert loaded.id == run_id
    assert loaded == replace(entry, id=run_id)
    assert store.get(run_id + 100) is None


def test_search_by_title_and_content_is_case_insensitive(store: HistoryStore) -> None:
    report = store.add(make_entry("Weekly report"))
    notes = store.add(make_entry("Meeting notes", content="Discuss the BUDGET"))
    assert [e.id for e in store.search(HistoryQuery(text="weekly"))] == [report]
    assert [e.id for e in store.search(HistoryQuery(text="budget"))] == [notes]
    assert [e.id for e in store.search(HistoryQuery(text="print("))] == [notes, report]


def test_search_treats_wildcards_literally(store: HistoryStore) -> None:
    store.add(make_entry("100% done"))
    store.add(make_entry("1000 done"))
    store.add(make_entry("snake_case"))
    store.add(make_entry("snakeXcase"))
    assert [e.title for e in store.search(HistoryQuery(text="100%"))] == ["100% done"]
    assert [e.title for e in store.search(HistoryQuery(text="snake_"))] == ["snake_case"]


def test_filters_by_type_and_date_and_sorts(store: HistoryStore) -> None:
    first = store.add(make_entry("a", days=0))
    second = store.add(make_entry("b", task_type=TaskType.CODE, days=1))
    third = store.add(make_entry("c", task_type=TaskType.CODE, days=2))
    assert [e.id for e in store.search()] == [third, second, first]
    assert [e.id for e in store.search(HistoryQuery(newest_first=False))] == [first, second, third]
    code_only = store.search(HistoryQuery(task_type=TaskType.CODE))
    assert [e.id for e in code_only] == [third, second]
    day = date(2026, 11, 21)
    assert [e.id for e in store.search(HistoryQuery(since=day, until=day))] == [second]
    assert [e.id for e in store.search(HistoryQuery(since=day))] == [third, second]


def test_rename_duplicate_and_delete(store: HistoryStore) -> None:
    run_id = store.add(make_entry())
    store.rename(run_id, "Renamed")
    copy_id = store.duplicate(run_id)
    copy = store.get(copy_id)
    assert copy is not None
    assert copy.title == "Renamed (copy)"
    assert copy.fields == make_entry().fields
    store.delete(run_id)
    assert store.get(run_id) is None
    assert [e.id for e in store.search()] == [copy_id]
    with pytest.raises(KeyError):
        store.duplicate(run_id)


def test_deleting_removes_the_fields_too(tmp_path: Path) -> None:
    path = tmp_path / "data" / "history.db"
    store = HistoryStore(path)
    run_id = store.add(make_entry())
    store.delete(run_id)
    store.close()
    reopened = HistoryStore(path)
    assert reopened.search(HistoryQuery(text="print")) == []
    reopened.close()


def test_export_json(store: HistoryStore) -> None:
    first = store.add(make_entry("one"))
    store.add(make_entry("two", days=1))
    everything = json.loads(store.export_json())
    assert [item["title"] for item in everything] == ["one", "two"]
    selected = json.loads(store.export_json([first, 999]))
    assert len(selected) == 1
    item = selected[0]
    assert item["fields"][1] == {"name": "Snippet", "mode": "code", "content": "print('hi')\n"}
    assert item["started_at"] == "2026-11-20T09:30:00"
    assert item["status"] == "completed"
    assert item["hidden_summary"] == {"invisible": 3}


def test_task_type_for_fields() -> None:
    assert task_type_for([ContentMode.TEXT, ContentMode.TEXT]) is TaskType.TEXT
    assert task_type_for([ContentMode.CODE]) is TaskType.CODE
    assert task_type_for([ContentMode.TEXT, ContentMode.CODE]) is TaskType.MIXED
    assert task_type_for([]) is TaskType.TEXT


def test_default_title_uses_the_first_line_and_date() -> None:
    assert default_title(["", "\n  Hello world \nmore"], START) == "Hello world (2026-11-20 09:30)"
    long_title = default_title(["x" * 100], START)
    assert long_title.startswith("x" * 57 + "...")
    assert default_title(["", "  "], START) == "Untitled (2026-11-20 09:30)"


def test_entry_from_summary_keeps_what_was_typed() -> None:
    text_field = Field("Intro", "Hello world", ContentMode.TEXT)
    code_field = Field("Code", "x = 1\n", ContentMode.CODE)
    summary = SessionSummary(
        state=SessionState.ENDED,
        results=(FieldResult(text_field, "Hello"), FieldResult(code_field, "")),
        started_at=START,
        ended_at=START + timedelta(minutes=2),
        active_seconds=60.0,
        stops=1,
    )
    entry = entry_from_summary(
        summary,
        title="Partial",
        task_type=TaskType.MIXED,
        timing_mode=TimingMode.SPEED,
        timing_value="normal",
        hidden_summary={"bidi": 1},
    )
    assert entry.status is RunStatus.ENDED_EARLY
    assert [f.content for f in entry.fields] == ["Hello", ""]
    assert entry.chars == 5
    assert entry.wpm == pytest.approx(1.0)
    assert entry.hidden_summary == {"bidi": 1}
    finished = entry_from_summary(
        SessionSummary(SessionState.FINISHED, (), START, START, 0.0, 0),
        title="t",
        task_type=TaskType.TEXT,
        timing_mode=TimingMode.SPEED,
        timing_value="low",
    )
    assert finished.status is RunStatus.COMPLETED
    assert finished.wpm is None
