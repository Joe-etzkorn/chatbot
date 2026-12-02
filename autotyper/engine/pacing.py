"""Speed presets, total-time feasibility and the closed-loop pacing controller.

Both timing modes end up as a target duration. The `Pacer` compares the time
left with the work left after every character and sets two scales: one for
the gaps between keys and one for natural pauses. Spare time goes mostly into
extra pauses at natural points (sentence ends, line ends, words), weighted by
`slot_weight`, rather than into slowing every key evenly.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Protocol

from autotyper.engine.code_mode import in_indentation

MAX_WPM = 90.0
MIN_WPM = 5.0
CODE_SPEED_FACTOR = 0.8
CHARS_PER_WORD = 5


class TimingMode(Enum):
    """Exactly one is active: a speed preset or a total duration."""

    SPEED = "speed"
    TOTAL_TIME = "total_time"


class SpeedPreset(Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


@dataclass(frozen=True)
class WpmRange:
    """Overall words per minute, pauses included."""

    low: float
    high: float


DEFAULT_PRESETS = MappingProxyType(
    {
        SpeedPreset.LOW: WpmRange(15, 25),
        SpeedPreset.NORMAL: WpmRange(30, 40),
        SpeedPreset.HIGH: WpmRange(50, 65),
    }
)


def words_per_minute(chars: int, seconds: float) -> float:
    if seconds <= 0:
        return math.inf
    return chars / CHARS_PER_WORD / (seconds / 60)


def preset_target_seconds(
    text_chars: int, code_chars: int, wpm: WpmRange, rng: random.Random
) -> float:
    """Duration for a speed preset; code is typed at a slower rate."""
    rate = rng.uniform(wpm.low, wpm.high)
    minutes = text_chars / CHARS_PER_WORD / rate
    minutes += code_chars / CHARS_PER_WORD / (rate * CODE_SPEED_FACTOR)
    return minutes * 60


@dataclass(frozen=True)
class Feasibility:
    required_wpm: float
    ok: bool
    message: str


def check_total_time(chars: int, seconds: float, *, allow_long_breaks: bool) -> Feasibility:
    """Whether `chars` can be typed in `seconds` at a human-like speed."""
    wpm = words_per_minute(chars, seconds)
    if seconds <= 0 or chars <= 0:
        return Feasibility(wpm, False, "Enter a duration and some text to type.")
    if wpm > MAX_WPM:
        return Feasibility(
            wpm,
            False,
            f"This needs {wpm:.0f} WPM, faster than the human-like limit of {MAX_WPM:.0f} WPM. "
            "Choose a longer time.",
        )
    if wpm < MIN_WPM and not allow_long_breaks:
        return Feasibility(
            wpm,
            False,
            f"This needs only {wpm:.1f} WPM, below {MIN_WPM:.0f} WPM. "
            'Choose a shorter time or turn on "allow long breaks".',
        )
    return Feasibility(wpm, True, f"About {wpm:.0f} WPM.")


def slot_weight(text: str, index: int, *, code: bool) -> float:
    """How much spare time the pause after `text[index]` may absorb."""
    char = text[index]
    following = text[index + 1 : index + 2]
    if char == "\n":
        blank = following == "\n" or (index > 0 and text[index - 1] == "\n")
        return 12.0 if blank else 8.0
    if code:
        if char == " " and not in_indentation(text, index):
            return 0.5
        if char in ",;":
            return 1.5
        return 0.0
    if char in ".!?" and (not following or following.isspace()):
        return 6.0
    if char in ",;:":
        return 3.0
    if char == " ":
        return 1.0
    return 0.0


@dataclass(frozen=True)
class CostProfile:
    """Remaining work from each index on: key time, natural pauses and slot weight.

    Each tuple has one entry per character plus a final 0, so index `n` means
    "nothing left".
    """

    key_suffix: tuple[float, ...]
    pause_suffix: tuple[float, ...]
    slot_suffix: tuple[float, ...]

    @classmethod
    def from_costs(
        cls, keys: Sequence[float], pauses: Sequence[float], slots: Sequence[float]
    ) -> CostProfile:
        if not len(keys) == len(pauses) == len(slots):
            raise ValueError("Cost sequences must have the same length.")
        return cls(_suffix(keys), _suffix(pauses), _suffix(slots))

    @property
    def length(self) -> int:
        return len(self.key_suffix) - 1


def _suffix(values: Sequence[float]) -> tuple[float, ...]:
    totals = [0.0] * (len(values) + 1)
    for index in range(len(values) - 1, -1, -1):
        totals[index] = totals[index + 1] + values[index]
    return tuple(totals)


class PacingControl(Protocol):
    @property
    def key_scale(self) -> float: ...

    @property
    def pause_scale(self) -> float: ...

    @property
    def target_seconds(self) -> float | None: ...

    def update(self, index: int, elapsed: float) -> None:
        """Recalculate after the character at `index` was typed."""
        ...

    def extra_pause(self, weight: float) -> float:
        """Spare time to add at a pause slot of `weight`."""
        ...


class FixedPacer:
    """Natural speed with no target; used for dry runs."""

    @property
    def key_scale(self) -> float:
        return 1.0

    @property
    def pause_scale(self) -> float:
        return 1.0

    @property
    def target_seconds(self) -> float | None:
        return None

    def update(self, index: int, elapsed: float) -> None:
        """Nothing to adjust."""

    def extra_pause(self, weight: float) -> float:
        return 0.0


@dataclass(frozen=True)
class PacingLimits:
    key_scale_min: float = 0.45
    key_scale_max: float = 1.6
    # Share of spare time that goes into slower keys; the rest becomes pauses.
    key_share: float = 0.25
    pause_scale_min: float = 0.15
    jitter_sigma: float = 0.3


class Pacer:
    """Steers the run to finish at `target_seconds` of active typing time."""

    def __init__(
        self,
        profile: CostProfile,
        target_seconds: float,
        limits: PacingLimits | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._profile = profile
        self._target = target_seconds
        self._limits = limits or PacingLimits()
        self._rng = rng or random.Random()
        self._key_scale = 1.0
        self._pause_scale = 1.0
        self._per_weight = 0.0
        self._slots_left = 0.0

    @property
    def key_scale(self) -> float:
        return self._key_scale

    @property
    def pause_scale(self) -> float:
        return self._pause_scale

    @property
    def target_seconds(self) -> float | None:
        return self._target

    def update(self, index: int, elapsed: float) -> None:
        limits = self._limits
        profile = self._profile
        index = min(max(index, 0), profile.length - 1) if profile.length else 0
        keys_left = profile.key_suffix[min(index + 1, profile.length)]
        pauses_left = profile.pause_suffix[index]
        self._slots_left = profile.slot_suffix[index]
        remaining = self._target - elapsed

        if remaining <= keys_left + pauses_left:
            self._per_weight = 0.0
            pause_scale = 1.0
            if pauses_left > 0:
                pause_scale = (remaining - keys_left) / pauses_left
            self._pause_scale = min(1.0, max(limits.pause_scale_min, pause_scale))
            key_scale = 1.0
            if keys_left > 0:
                key_scale = (remaining - pauses_left * self._pause_scale) / keys_left
            self._key_scale = min(1.0, max(limits.key_scale_min, key_scale))
            return

        spare = remaining - keys_left - pauses_left
        key_scale = 1.0
        if keys_left > 0:
            key_scale = min(limits.key_scale_max, 1.0 + limits.key_share * spare / keys_left)
        self._key_scale = key_scale
        self._pause_scale = 1.0
        spare -= keys_left * (key_scale - 1.0)
        if self._slots_left > 0:
            self._per_weight = spare / self._slots_left
        else:
            self._per_weight = 0.0
            if keys_left > 0:
                self._key_scale = (remaining - pauses_left) / keys_left

    def extra_pause(self, weight: float) -> float:
        if weight <= 0 or self._per_weight <= 0:
            return 0.0
        extra = weight * self._per_weight
        if self._slots_left > weight * (1 + 1e-9):
            sigma = self._limits.jitter_sigma
            extra *= self._rng.lognormvariate(-(sigma**2) / 2, sigma)
        return extra
