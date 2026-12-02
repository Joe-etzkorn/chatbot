"""User settings, saved as JSON in the app data folder.

Loading never fails: a missing or unreadable file gives the defaults, and a
single invalid value falls back to its default without losing the others.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field, fields, replace
from enum import Enum
from pathlib import Path
from typing import Any

from autotyper.engine.code_mode import CodeOptions, EditorStrategy, IndentKeys
from autotyper.engine.humanizer import HumanizerConfig
from autotyper.engine.pacing import SpeedPreset, TimingMode, WpmRange
from autotyper.engine.session import BetweenFields, NewlineKey, SessionOptions
from autotyper.text.sanitizer import Category, default_fixes

logger = logging.getLogger(__name__)

APP_NAME = "AutoTyper"
SETTINGS_FILE = "settings.json"
TAB_WIDTHS = (2, 4, 8)


def app_data_dir() -> Path:
    """`%APPDATA%\\AutoTyper` on Windows; `~/.config/AutoTyper` elsewhere."""
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME


class Theme(Enum):
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


def _text_fixes() -> frozenset[Category]:
    return default_fixes(code=False)


def _code_fixes() -> frozenset[Category]:
    return default_fixes(code=True)


@dataclass(frozen=True)
class Settings:
    timing_mode: TimingMode = TimingMode.SPEED
    speed_preset: SpeedPreset = SpeedPreset.NORMAL
    low_wpm: tuple[float, float] = (15.0, 25.0)
    normal_wpm: tuple[float, float] = (30.0, 40.0)
    high_wpm: tuple[float, float] = (50.0, 65.0)
    total_seconds: int = 30 * 60
    allow_long_breaks: bool = False
    typo_chance: float = 0.03
    text_newline: NewlineKey = NewlineKey.SHIFT_ENTER
    code_strategy: EditorStrategy = EditorStrategy.COMPENSATE
    indent_keys: IndentKeys = IndentKeys.SPACES
    tab_width: int = 4
    dismiss_autocomplete: bool = True
    text_fixes: frozenset[Category] = field(default_factory=_text_fixes)
    code_fixes: frozenset[Category] = field(default_factory=_code_fixes)
    countdown_seconds: int = 10
    resume_delay_seconds: float = 2.0
    between_fields: BetweenFields = BetweenFields.WAIT_FOR_RESUME
    between_fields_seconds: int = 10
    focus_loss_alert: bool = True
    alarm_enabled: bool = True
    alarm_start_percent: int = 95
    alarm_wav: str = ""
    alarm_max_minutes: int = 30
    theme: Theme = Theme.SYSTEM

    def wpm_range(self, preset: SpeedPreset) -> WpmRange:
        low, high = {
            SpeedPreset.LOW: self.low_wpm,
            SpeedPreset.NORMAL: self.normal_wpm,
            SpeedPreset.HIGH: self.high_wpm,
        }[preset]
        return WpmRange(low, high)

    def code_options(self) -> CodeOptions:
        return CodeOptions(
            strategy=self.code_strategy,
            indent_keys=self.indent_keys,
            tab_width=self.tab_width,
            dismiss_autocomplete=self.dismiss_autocomplete,
        )

    def session_options(self) -> SessionOptions:
        return SessionOptions(
            code=self.code_options(),
            text_newline=self.text_newline,
            countdown=float(self.countdown_seconds),
            resume_delay=self.resume_delay_seconds,
            between_fields=self.between_fields,
            between_fields_delay=float(self.between_fields_seconds),
        )

    def humanizer_config(self) -> HumanizerConfig:
        return replace(
            HumanizerConfig(), typo_chance=self.typo_chance, code_typo_chance=self.typo_chance / 2
        )

    def validated(self) -> Settings:
        """A copy with every number clamped to a sensible range."""
        return replace(
            self,
            low_wpm=_wpm_pair(self.low_wpm),
            normal_wpm=_wpm_pair(self.normal_wpm),
            high_wpm=_wpm_pair(self.high_wpm),
            total_seconds=max(1, self.total_seconds),
            typo_chance=_clamp(self.typo_chance, 0.0, 0.2),
            tab_width=self.tab_width if self.tab_width in TAB_WIDTHS else 4,
            countdown_seconds=int(_clamp(self.countdown_seconds, 0, 60)),
            resume_delay_seconds=_clamp(self.resume_delay_seconds, 0.0, 30.0),
            between_fields_seconds=int(_clamp(self.between_fields_seconds, 0, 600)),
            alarm_start_percent=int(_clamp(self.alarm_start_percent, 50, 100)),
            alarm_max_minutes=int(_clamp(self.alarm_max_minutes, 1, 240)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {item.name: _encode(getattr(self, item.name)) for item in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        defaults = cls()
        values: dict[str, Any] = {}
        for item in fields(cls):
            if item.name not in data:
                continue
            default = getattr(defaults, item.name)
            try:
                values[item.name] = _decode(default, data[item.name])
            except (TypeError, ValueError):
                logger.warning("Ignoring invalid setting %s=%r", item.name, data[item.name])
        return replace(defaults, **values).validated()


class SettingsStore:
    """Loads and atomically saves `Settings`."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_dir() / SETTINGS_FILE

    def load(self) -> Settings:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (OSError, ValueError):
            logger.warning("Could not read %s; using default settings", self.path)
            return Settings()
        if not isinstance(data, dict):
            logger.warning("Unexpected content in %s; using default settings", self.path)
            return Settings()
        return Settings.from_dict(data)

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings.to_dict(), indent=2, sort_keys=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(payload)
            Path(temporary).replace(self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _wpm_pair(pair: tuple[float, float]) -> tuple[float, float]:
    low = _clamp(pair[0], 1.0, 200.0)
    high = _clamp(pair[1], low, 200.0)
    return (low, high)


def _encode(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, frozenset):
        return sorted(_encode(item) for item in value)
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    return value


def _decode(default: Any, raw: Any) -> Any:
    """Convert `raw` to the type of `default`, or raise ValueError/TypeError."""
    if isinstance(default, Enum):
        return type(default)(raw)
    if isinstance(default, bool):
        if not isinstance(raw, bool):
            raise TypeError("expected a boolean")
        return raw
    if isinstance(default, int):
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise TypeError("expected an integer")
        return raw
    if isinstance(default, float):
        if isinstance(raw, bool) or not isinstance(raw, int | float):
            raise TypeError("expected a number")
        return float(raw)
    if isinstance(default, str):
        if not isinstance(raw, str):
            raise TypeError("expected text")
        return raw
    if isinstance(default, tuple):
        if not isinstance(raw, list) or len(raw) != len(default):
            raise TypeError("expected a list of numbers")
        return tuple(_decode(item, value) for item, value in zip(default, raw, strict=True))
    if isinstance(default, frozenset):
        if not isinstance(raw, list):
            raise TypeError("expected a list")
        return frozenset(Category(item) for item in raw)
    raise TypeError(f"unsupported setting type {type(default).__name__}")
