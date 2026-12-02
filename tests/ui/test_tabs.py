from collections import Counter
from datetime import date, datetime, timedelta

import pytest

from autotyper.engine.pacing import TimingMode
from autotyper.engine.session import ContentMode
from autotyper.storage.history import HistoryEntry, RunStatus, SavedField, TaskType
from autotyper.text.sanitizer import Category, scan
from autotyper.ui import theme
from autotyper.ui.field_card import badge_text, changes_text
from autotyper.ui.history_tab import describe_entry, parse_date
from autotyper.ui.typer_tab import parse_duration
from tests.ui.conftest import Harness

START = datetime(2026, 11, 20, 9, 30)


def entry(
    title: str, *, content: str = "body", kind: TaskType = TaskType.TEXT, days: int = 0
) -> HistoryEntry:
    started = START + timedelta(days=days)
    return HistoryEntry(
        title=title,
        task_type=kind,
        fields=(SavedField("Main", ContentMode.TEXT, content),),
        timing_mode=TimingMode.TOTAL_TIME,
        timing_value="1800",
        started_at=started,
        ended_at=started + timedelta(minutes=31),
        active_seconds=1790.0,
        chars=len(content),
        wpm=31.4,
        stops=1,
        status=RunStatus.COMPLETED,
        notes="for the team",
        hidden_summary={"unusual_space": 2},
    )


def test_describe_entry() -> None:
    text = describe_entry(entry("Weekly report", content="Line one"))
    assert text.splitlines()[0] == "Weekly report"
    assert "Type: text \u00b7 Status: completed \u00b7 Timing: total time 30 min" in text
    assert "typing time 29 min" in text
    assert "8 characters \u00b7 31 WPM \u00b7 1 stop\n" in text
    assert "Hidden characters found: 2 unusual space" in text
    assert "Notes:\nfor the team" in text
    assert text.endswith("--- Field 1: Main (text) ---\nLine one")


def test_parse_date() -> None:
    assert parse_date(" 2026-11-20 ") == date(2026, 11, 20)
    assert parse_date("") is None
    with pytest.raises(ValueError, match="Invalid isoformat"):
        parse_date("20/11/2026")


@pytest.mark.parametrize(
    ("values", "seconds"),
    [(("1", "30", ""), 5400), (("", "", "45"), 45), (("", "", ""), 0), (("x", "1", ""), -1)],
)
def test_parse_duration(values: tuple[str, str, str], seconds: int) -> None:
    assert parse_duration(*values) == seconds


def test_badge_and_change_texts() -> None:
    assert badge_text(scan("fine", code=False)) == ("No hidden characters", theme.OK_COLOR)
    assert badge_text(scan("a\u200bb", code=False)) == ("1 found", theme.WARNING_COLOR)
    blocked = scan("caf\u00e9", code=False, can_type=lambda c: c.isascii())
    assert badge_text(blocked) == ("1 can't be typed", theme.ERROR_COLOR)
    changes = Counter({Category.INVISIBLE: 2, Category.TYPOGRAPHIC: 1})
    assert changes_text(changes) == (
        "Cleaned: 2 zero-width and invisible characters, 1 smart quotes, dashes and ellipses"
    )
    assert changes_text(Counter()) == "Nothing to clean"


def test_history_tab_filters_and_sorts(harness: Harness) -> None:
    store = harness.history
    first = store.add(entry("Budget plan", content="numbers"))
    second = store.add(entry("Code review", content="print(1)", kind=TaskType.CODE, days=1))
    third = store.add(entry("Notes", content="the budget again", days=2))
    tab = harness.app.history_tab
    tab.refresh()
    assert [e.id for e in tab.entries] == [third, second, first]

    tab.search_entry.insert(0, "budget")
    tab.refresh()
    assert [e.id for e in tab.entries] == [third, first]

    tab.search_entry.delete(0, "end")
    tab.type_filter.set("Code")
    tab.refresh()
    assert [e.id for e in tab.entries] == [second]

    tab.type_filter.set("All types")
    tab.date_entries[0].insert(0, "2026-11-21")
    tab.sort.set("Oldest first")
    tab.refresh()
    assert [e.id for e in tab.entries] == [second, third]


def test_invalid_dates_are_marked_and_ignored(harness: Harness) -> None:
    harness.history.add(entry("Only one"))
    tab = harness.app.history_tab
    tab.date_entries[1].insert(0, "yesterday")
    tab.refresh()
    assert len(tab.entries) == 1
    assert tab.date_entries[1].cget("border_color") == theme.ERROR_COLOR


def test_history_actions(harness: Harness) -> None:
    run_id = harness.history.add(entry("Original"))
    tab = harness.app.history_tab
    tab.refresh()
    assert tab.selected is None
    assert all(button.cget("state") == "disabled" for button in tab.action_buttons)

    tab.select(run_id)
    assert tab.selected is not None
    assert "Original" in tab.detail.get("1.0", "end")
    assert all(button.cget("state") == "normal" for button in tab.action_buttons)

    tab.duplicate_selected()
    assert [e.title for e in tab.entries] == ["Original (copy)", "Original"]
    assert tab.selected is not None
    assert tab.selected.title == "Original (copy)"

    harness.prompts.text = "Renamed"
    tab.rename_selected()
    assert tab.selected.title == "Renamed"

    harness.prompts.answer = False
    tab.delete_selected()
    assert len(tab.entries) == 2
    harness.prompts.answer = True
    tab.delete_selected()
    assert [e.title for e in tab.entries] == ["Original"]
    assert tab.selected is None


def test_export_with_nothing_listed(harness: Harness) -> None:
    tab = harness.app.history_tab
    tab.export()
    assert tab.status.cget("text") == "Nothing to export."
