import json
from pathlib import Path

import pytest

from autotyper.engine.code_mode import EditorStrategy, IndentKeys
from autotyper.engine.pacing import SpeedPreset, TimingMode, WpmRange
from autotyper.engine.session import BetweenFields, NewlineKey
from autotyper.storage.settings import (
    APP_NAME,
    Settings,
    SettingsStore,
    Theme,
    app_data_dir,
)
from autotyper.text.sanitizer import Category, default_fixes


def test_defaults_match_the_documented_behavior() -> None:
    settings = Settings()
    assert settings.timing_mode is TimingMode.SPEED
    assert settings.wpm_range(SpeedPreset.LOW) == WpmRange(15, 25)
    assert settings.wpm_range(SpeedPreset.NORMAL) == WpmRange(30, 40)
    assert settings.wpm_range(SpeedPreset.HIGH) == WpmRange(50, 65)
    assert settings.text_newline is NewlineKey.SHIFT_ENTER
    assert settings.dismiss_autocomplete
    assert settings.countdown_seconds == 10
    assert settings.resume_delay_seconds == 2.0
    assert settings.between_fields is BetweenFields.WAIT_FOR_RESUME
    assert settings.focus_loss_alert
    assert settings.alarm_start_percent == 95
    assert settings.text_fixes == default_fixes(code=False)
    assert settings.code_fixes == default_fixes(code=True)


def test_engine_options_follow_the_settings() -> None:
    settings = Settings(
        code_strategy=EditorStrategy.RAW,
        indent_keys=IndentKeys.TAB_PER_LEVEL,
        tab_width=2,
        dismiss_autocomplete=False,
        text_newline=NewlineKey.ENTER,
        countdown_seconds=5,
        resume_delay_seconds=1.5,
        between_fields=BetweenFields.AUTO_CONTINUE,
        between_fields_seconds=7,
        typo_chance=0.04,
    )
    options = settings.session_options()
    assert options.code.strategy is EditorStrategy.RAW
    assert options.code.indent_keys is IndentKeys.TAB_PER_LEVEL
    assert options.code.tab_width == 2
    assert not options.code.dismiss_autocomplete
    assert options.text_newline is NewlineKey.ENTER
    assert (options.countdown, options.resume_delay) == (5.0, 1.5)
    assert options.between_fields is BetweenFields.AUTO_CONTINUE
    assert options.between_fields_delay == 7.0
    config = settings.humanizer_config()
    assert (config.typo_chance, config.code_typo_chance) == (0.04, 0.02)


def test_round_trip_through_the_store(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "nested" / "settings.json")
    settings = Settings(
        timing_mode=TimingMode.TOTAL_TIME,
        speed_preset=SpeedPreset.HIGH,
        normal_wpm=(28.0, 36.0),
        total_seconds=5400,
        allow_long_breaks=True,
        text_fixes=frozenset({Category.BIDI, Category.LOOKALIKE}),
        alarm_wav="C:/sounds/bell.wav",
        theme=Theme.DARK,
    )
    store.save(settings)
    assert store.load() == settings
    assert list(store.path.parent.iterdir()) == [store.path]


def test_missing_or_corrupt_files_give_defaults(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    assert store.load() == Settings()
    store.path.write_text("{not json", encoding="utf-8")
    assert store.load() == Settings()
    store.path.write_text("[1, 2]", encoding="utf-8")
    assert store.load() == Settings()


def test_invalid_values_fall_back_one_by_one(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.path.write_text(
        json.dumps(
            {
                "timing_mode": "total_time",
                "speed_preset": "turbo",
                "tab_width": "four",
                "allow_long_breaks": 1,
                "countdown_seconds": 3,
                "low_wpm": [10, "x"],
                "code_fixes": ["bidi", "nonsense"],
                "unknown_key": True,
            }
        ),
        encoding="utf-8",
    )
    settings = store.load()
    assert settings.timing_mode is TimingMode.TOTAL_TIME
    assert settings.countdown_seconds == 3
    defaults = Settings()
    assert settings.speed_preset is defaults.speed_preset
    assert settings.tab_width == defaults.tab_width
    assert settings.allow_long_breaks is defaults.allow_long_breaks
    assert settings.low_wpm == defaults.low_wpm
    assert settings.code_fixes == defaults.code_fixes


def test_validation_clamps_out_of_range_numbers() -> None:
    settings = Settings.from_dict(
        {
            "tab_width": 3,
            "typo_chance": 0.9,
            "countdown_seconds": -4,
            "alarm_start_percent": 10,
            "high_wpm": [80, 40],
            "total_seconds": 0,
        }
    )
    assert settings.tab_width == 4
    assert settings.typo_chance == 0.2
    assert settings.countdown_seconds == 0
    assert settings.alarm_start_percent == 50
    assert settings.high_wpm == (80.0, 80.0)
    assert settings.total_seconds == 1


def test_app_data_dir_uses_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert app_data_dir() == tmp_path / APP_NAME
    monkeypatch.delenv("APPDATA")
    assert app_data_dir().name == APP_NAME
