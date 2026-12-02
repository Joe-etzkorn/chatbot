"""Human-like timing and typo model.

Ported from the original `auto.py`: drifting tempo, word bursts, letter-pair
and finger rhythm, Shift reach, fatigue, pauses and realistic typos. All
randomness comes from the injected `random.Random`, so runs are reproducible.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from enum import Enum

from autotyper.engine.code_mode import in_indentation

# Neighbouring keys on a QWERTY keyboard, for realistic typos.
ADJACENT: dict[str, str] = {
    "q": "wa",
    "w": "qeas",
    "e": "wrsd",
    "r": "etdf",
    "t": "ryfg",
    "y": "tugh",
    "u": "yihj",
    "i": "uojk",
    "o": "ipkl",
    "p": "ol",
    "a": "qwsz",
    "s": "awedxz",
    "d": "serfcx",
    "f": "drtgvc",
    "g": "ftyhbv",
    "h": "gyujnb",
    "j": "huikmn",
    "k": "jiolm",
    "l": "kop",
    "z": "asx",
    "x": "zsdc",
    "c": "xdfv",
    "v": "cfgb",
    "b": "vghn",
    "n": "bhjm",
    "m": "njk",
}

# Finger typing each key: 0-3 left hand, 4-7 right hand.
_FINGER_KEYS = ("qaz1", "wsx2", "edc3", "rfvtgb45", "yhnujm67", "ik,8", "ol.9", "p;/'0-=[]")
FINGER: dict[str, int] = {key: finger for finger, keys in enumerate(_FINGER_KEYS) for key in keys}

COMMON_PAIRS = frozenset(
    "th he in er an re on at en nd ti es or te of ed is it al ar st to nt ng se "
    "ha as ou io le ve co me de hi ri ro ic ne ea ra ce li ch ll be ma si om ur".split()
)

COMMON_WORDS = frozenset(
    "the be to of and a in that have i it for not on with he as you do at this "
    "but his by from they we say her she or an will my one all would there their "
    "what so up out if about who get which go me when make can like time no just "
    "him know take people into year your good some could them see other than then "
    "now look only come its over think also back after use two how our work first "
    "well way even new want because any these give day most us is are was were "
    "has had been".split()
)

_BLOCK_OPENERS = (":", "{", "(", "[")

# A pause rule: (chance, shortest, longest) in seconds.
PauseRule = tuple[float, float, float]


class TypoKind(Enum):
    ADJACENT = "adjacent"
    SWAP = "swap"
    DOUBLE = "double"
    SKIP = "skip"


@dataclass(frozen=True)
class HumanizerConfig:
    """All tuning values of the timing and typo model, in seconds and factors."""

    char_delay_min: float = 0.10
    char_delay_max: float = 0.40
    burst_chance: float = 0.40
    burst_factor: float = 0.6
    tempo_min: float = 0.70
    tempo_max: float = 1.45
    tempo_drift: float = 0.10
    key_hold_min: float = 0.05
    key_hold_max: float = 0.13

    word_start_factor: float = 1.25
    common_word_factor: float = 0.80
    long_word_factor: float = 1.15
    common_pair_factor: float = 0.70
    double_letter_factor: float = 0.75
    same_finger_factor: float = 1.30
    alt_hand_factor: float = 0.85
    shift_reach_min: float = 0.03
    shift_reach_max: float = 0.09
    modifier_lead_min: float = 0.02
    modifier_lead_max: float = 0.06
    modifier_trail_min: float = 0.01
    modifier_trail_max: float = 0.04
    digit_factor: float = 1.25
    symbol_factor: float = 1.20
    fatigue_max: float = 1.25
    fatigue_step: float = 0.0004
    rest_chance: float = 0.02
    control_gap_min: float = 0.08
    control_gap_max: float = 0.20

    word_pause: PauseRule = (0.15, 0.20, 1.00)
    sentence_pause: PauseRule = (0.70, 0.50, 2.50)
    comma_pause: PauseRule = (0.40, 0.20, 0.80)
    think_pause: PauseRule = (0.15, 3.0, 5.0)
    distraction_pause: PauseRule = (0.002, 3.0, 12.0)

    code_line_end_pause: PauseRule = (0.35, 0.30, 1.20)
    code_blank_line_pause: PauseRule = (0.60, 1.00, 3.00)
    code_block_start_pause: PauseRule = (0.50, 0.80, 2.50)
    code_think_pause: PauseRule = (0.08, 3.0, 5.0)
    code_word_pause: PauseRule = (0.075, 0.20, 1.00)
    code_separator_pause: PauseRule = (0.20, 0.20, 0.80)

    typo_chance: float = 0.03
    code_typo_chance: float = 0.015
    typo_kinds: tuple[tuple[TypoKind, float], ...] = (
        (TypoKind.ADJACENT, 0.50),
        (TypoKind.SWAP, 0.20),
        (TypoKind.DOUBLE, 0.15),
        (TypoKind.SKIP, 0.15),
    )
    # Chance the mistake is noticed after 0, 1, 2 or 3 more keys.
    typo_run_on: tuple[float, ...] = (0.35, 0.30, 0.20, 0.15)
    typo_react_min: float = 0.25
    typo_react_max: float = 0.90
    backspace_min: float = 0.06
    backspace_max: float = 0.16
    retype_pause_min: float = 0.10
    retype_pause_max: float = 0.35


@dataclass(frozen=True)
class Typo:
    """Wrong keys to type and then erase; no new typo starts before `safe_until`."""

    keys: str
    safe_until: int


def pause_rules(config: HumanizerConfig, text: str, index: int, *, code: bool) -> list[PauseRule]:
    """Every pause that may follow `text[index]`; each is drawn independently."""
    char = text[index]
    rules: list[PauseRule] = []
    if code:
        if char == "\n":
            line = text[text.rfind("\n", 0, index) + 1 : index]
            if not line.strip() or text[index + 1 : index + 2] == "\n":
                rules.append(config.code_blank_line_pause)
            elif line.rstrip().endswith(_BLOCK_OPENERS):
                rules.append(config.code_block_start_pause)
            else:
                rules.append(config.code_line_end_pause)
            rules.append(config.code_think_pause)
        elif char == " " and not in_indentation(text, index):
            rules.append(config.code_word_pause)
        elif char in ",;":
            rules.append(config.code_separator_pause)
    else:
        if char in ".!?":
            rules.append(config.sentence_pause)
        elif char == ",":
            rules.append(config.comma_pause)
        elif char == " ":
            rules.append(config.word_pause)
        if char in ".!?\n":
            rules.append(config.think_pause)
    rules.append(config.distraction_pause)
    return rules


def expected_pause(config: HumanizerConfig, text: str, index: int, *, code: bool) -> float:
    """Mean pause after `text[index]`, matching `Humanizer.pause_after`."""
    return sum(
        chance * (low + high) / 2
        for chance, low, high in pause_rules(config, text, index, code=code)
    )


class Humanizer:
    """Stateful timing source for one typing session."""

    def __init__(self, config: HumanizerConfig | None = None, rng: random.Random | None = None):
        self.config = config or HumanizerConfig()
        self._rng = rng or random.Random()
        self._fatigue = 1.0
        self._tempo = 1.0
        self._burst = 1.0
        self._prev = ""
        self._word = ""

    def source_gap(self, text: str, index: int, *, shift: bool, code: bool) -> float:
        """Seconds from the previous key-down to the key-down of `text[index]`."""
        char = text[index]
        if char.isalpha() and (index == 0 or not text[index - 1].isalpha()):
            end = index
            while end < len(text) and text[end].isalpha():
                end += 1
            self._word = text[index:end].lower()
        return self._gap(char, shift=shift, code=code)

    def key_gap(self, char: str, *, shift: bool, code: bool) -> float:
        """Gap before a key that isn't part of the source text (typos, indentation)."""
        return self._gap(char, shift=shift, code=code)

    def control_gap(self) -> float:
        """Gap before an editing shortcut such as Esc or Ctrl+Shift+End."""
        return self._rng.uniform(self.config.control_gap_min, self.config.control_gap_max)

    def hold(self) -> float:
        return self._rng.uniform(self.config.key_hold_min, self.config.key_hold_max)

    def modifier_lead(self) -> float:
        """How long a modifier is down before its key."""
        return self._rng.uniform(self.config.modifier_lead_min, self.config.modifier_lead_max)

    def modifier_trail(self) -> float:
        """How long a modifier stays down after its key is released."""
        return self._rng.uniform(self.config.modifier_trail_min, self.config.modifier_trail_max)

    def react_pause(self) -> float:
        """The "wait, that's wrong" moment before backspacing a typo."""
        return self._rng.uniform(self.config.typo_react_min, self.config.typo_react_max)

    def backspace_gap(self) -> float:
        return self._rng.uniform(self.config.backspace_min, self.config.backspace_max)

    def retype_pause(self) -> float:
        return self._rng.uniform(self.config.retype_pause_min, self.config.retype_pause_max)

    def pause_after(self, text: str, index: int, *, code: bool) -> float:
        total = 0.0
        for chance, low, high in pause_rules(self.config, text, index, code=code):
            if self._rng.random() < chance:
                total += self._rng.uniform(low, high)
        return total

    def plan_typo(self, text: str, index: int, *, code: bool) -> Typo | None:
        """Maybe make a mistake on `text[index]`; only letters get typos."""
        config = self.config
        char = text[index]
        if char.lower() not in ADJACENT:
            return None
        if self._rng.random() >= (config.code_typo_chance if code else config.typo_chance):
            return None

        following = text[index + 1] if index + 1 < len(text) else ""
        kinds = [kind for kind, _ in config.typo_kinds]
        weights = [weight for _, weight in config.typo_kinds]
        kind = self._rng.choices(kinds, weights=weights)[0]
        if kind is TypoKind.SWAP and following.lower() in ADJACENT and following != char:
            wrong, consumed = following + char, 2
        elif kind is TypoKind.DOUBLE and following != char:
            wrong, consumed = char + char, 1
        elif kind is TypoKind.SKIP and following.lower() in ADJACENT:
            wrong, consumed = "", 1
        else:
            neighbour = self._rng.choice(ADJACENT[char.lower()])
            wrong, consumed = (neighbour.upper() if char.isupper() else neighbour), 1

        run = self._rng.choices(range(len(config.typo_run_on)), weights=config.typo_run_on)[0]
        if not wrong:
            run = max(run, 1)  # a dropped letter only shows once the next one lands
        ahead = ""
        for next_char in text[index + consumed : index + consumed + run]:
            if code and not (next_char.isascii() and next_char.isalnum()):
                break
            if not next_char.isascii() or next_char in "\r\n\t":
                break
            ahead += next_char

        keys = wrong + ahead
        if not keys:
            return None
        return Typo(keys=keys, safe_until=index + consumed + len(ahead))

    def _gap(self, char: str, *, shift: bool, code: bool) -> float:
        config = self.config
        rng = self._rng
        prev = self._prev
        self._prev = char
        current, previous = char.lower(), prev.lower()
        word_start = char.isalpha() and not prev.isalpha()

        if word_start:
            tempo = self._tempo + 0.25 * (1.0 - self._tempo) + rng.gauss(0, config.tempo_drift)
            self._tempo = min(config.tempo_max, max(config.tempo_min, tempo))
            self._burst = config.burst_factor if rng.random() < config.burst_chance else 1.0

        base = (config.char_delay_min + config.char_delay_max) / 2 * self._tempo * self._burst
        if word_start:
            base *= config.word_start_factor
        elif char.isalpha() and self._word in COMMON_WORDS:
            base *= config.common_word_factor
        elif char.isalpha() and len(self._word) >= 9:
            base *= config.long_word_factor

        if current == previous:
            base *= config.double_letter_factor
        elif previous + current in COMMON_PAIRS:
            base *= config.common_pair_factor
        elif current in FINGER and previous in FINGER:
            if FINGER[current] == FINGER[previous]:
                base *= config.same_finger_factor
            elif (FINGER[current] < 4) != (FINGER[previous] < 4):
                base *= config.alt_hand_factor

        base *= rng.lognormvariate(0, 0.25) * self._fatigue
        base = min(config.char_delay_max, max(config.char_delay_min, base))
        if shift:
            base += rng.uniform(config.shift_reach_min, config.shift_reach_max)
        if char.isdigit():
            base *= config.digit_factor
        elif code and not char.isalnum() and not char.isspace():
            base *= config.symbol_factor

        self._fatigue = min(config.fatigue_max, self._fatigue + config.fatigue_step)
        if rng.random() < config.rest_chance:
            self._fatigue = max(1.0, self._fatigue - 0.05)
        return base
