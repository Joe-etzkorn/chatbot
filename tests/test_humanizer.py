import random
from dataclasses import replace

import pytest

from autotyper.engine.humanizer import (
    ADJACENT,
    Humanizer,
    HumanizerConfig,
    expected_pause,
    pause_rules,
)

SAMPLE = "The quick brown fox, it seems, jumps over 12 lazy dogs! Done.\nNext line?"
CODE = "def add(a, b):\n    total = a + b\n\n    return total\n"
ALWAYS_TYPO = replace(HumanizerConfig(), typo_chance=1.0, code_typo_chance=1.0)


def gaps(seed: int, text: str) -> list[float]:
    humanizer = Humanizer(rng=random.Random(seed))
    return [
        humanizer.source_gap(text, i, shift=text[i].isupper(), code=False) for i in range(len(text))
    ]


def test_same_seed_gives_same_timing() -> None:
    assert gaps(7, SAMPLE) == gaps(7, SAMPLE)
    assert gaps(7, SAMPLE) != gaps(8, SAMPLE)


def test_gaps_stay_within_configured_bounds() -> None:
    config = HumanizerConfig()
    upper = (config.char_delay_max + config.shift_reach_max) * max(
        config.digit_factor, config.symbol_factor
    )
    humanizer = Humanizer(rng=random.Random(1))
    for index in range(len(CODE)):
        gap = humanizer.source_gap(CODE, index, shift=CODE[index] in "():+", code=True)
        assert config.char_delay_min <= gap <= upper


def test_fatigue_slows_typing_down() -> None:
    text = "steady typing " * 200
    timing = gaps(3, text)
    assert sum(timing[-300:]) > sum(timing[:300])


def test_short_timings_are_within_ranges() -> None:
    config = HumanizerConfig()
    humanizer = Humanizer(rng=random.Random(2))
    for _ in range(200):
        assert config.key_hold_min <= humanizer.hold() <= config.key_hold_max
        assert config.modifier_lead_min <= humanizer.modifier_lead() <= config.modifier_lead_max
        assert config.modifier_trail_min <= humanizer.modifier_trail() <= config.modifier_trail_max
        assert config.typo_react_min <= humanizer.react_pause() <= config.typo_react_max
        assert config.backspace_min <= humanizer.backspace_gap() <= config.backspace_max
        assert config.retype_pause_min <= humanizer.retype_pause() <= config.retype_pause_max
        assert config.control_gap_min <= humanizer.control_gap() <= config.control_gap_max


def test_typos_only_on_letters() -> None:
    humanizer = Humanizer(ALWAYS_TYPO, random.Random(4))
    for index, char in enumerate(SAMPLE):
        typo = humanizer.plan_typo(SAMPLE, index, code=False)
        if char.lower() in ADJACENT:
            assert typo is not None
            assert typo.keys
            assert typo.safe_until > index
        else:
            assert typo is None


def test_text_typo_run_on_never_crosses_a_line_break() -> None:
    for seed in range(300):
        humanizer = Humanizer(ALWAYS_TYPO, random.Random(seed))
        text = "ab\ncd"
        typo = humanizer.plan_typo(text, 1, code=False)
        assert typo is not None
        assert "\n" not in typo.keys
        assert typo.safe_until <= 2


def test_code_typo_run_on_never_crosses_symbols() -> None:
    text = "value=ab(cd);ef.gh"
    for seed in range(300):
        humanizer = Humanizer(ALWAYS_TYPO, random.Random(seed))
        for index, char in enumerate(text):
            typo = humanizer.plan_typo(text, index, code=True)
            if typo is None:
                assert char.lower() not in ADJACENT
                continue
            assert all(key.isalnum() for key in typo.keys)
            assert all(c.isalnum() for c in text[index : typo.safe_until])


def test_typo_chance_is_respected() -> None:
    humanizer = Humanizer(replace(HumanizerConfig(), typo_chance=0.0), random.Random(5))
    assert all(humanizer.plan_typo(SAMPLE, i, code=False) is None for i in range(len(SAMPLE)))


def test_pause_rules_for_text() -> None:
    config = HumanizerConfig()
    assert pause_rules(config, "a. b", 1, code=False) == [
        config.sentence_pause,
        config.think_pause,
        config.distraction_pause,
    ]
    assert pause_rules(config, "a, b", 1, code=False)[0] == config.comma_pause
    assert pause_rules(config, "a b", 1, code=False)[0] == config.word_pause
    assert pause_rules(config, "ab", 0, code=False) == [config.distraction_pause]


def test_pause_rules_for_code() -> None:
    config = HumanizerConfig()
    newline_after = {
        i: pause_rules(config, CODE, i, code=True)[0] for i, c in enumerate(CODE) if c == "\n"
    }
    first, second, blank, last = sorted(newline_after)
    assert newline_after[first] == config.code_block_start_pause
    assert newline_after[second] == config.code_blank_line_pause
    assert newline_after[blank] == config.code_blank_line_pause
    assert newline_after[last] == config.code_line_end_pause
    indentation_space = CODE.index("    total")
    assert pause_rules(config, CODE, indentation_space, code=True) == [config.distraction_pause]
    inner_space = CODE.index(" = a")
    assert pause_rules(config, CODE, inner_space, code=True)[0] == config.code_word_pause


@pytest.mark.parametrize(
    ("text", "index", "code"),
    [("Hello. World", 5, False), ("a, b", 1, False), ("a b", 1, False), (CODE, 14, True)],
)
def test_expected_pause_matches_sampled_mean(text: str, index: int, code: bool) -> None:
    config = HumanizerConfig()
    humanizer = Humanizer(config, random.Random(9))
    samples = 40_000
    mean = sum(humanizer.pause_after(text, index, code=code) for _ in range(samples)) / samples
    assert mean == pytest.approx(expected_pause(config, text, index, code=code), rel=0.05)
