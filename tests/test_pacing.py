import math
import random

import pytest

from autotyper.engine.pacing import (
    DEFAULT_PRESETS,
    MAX_WPM,
    CostProfile,
    FixedPacer,
    Pacer,
    PacingLimits,
    SpeedPreset,
    WpmRange,
    check_total_time,
    preset_target_seconds,
    slot_weight,
    words_per_minute,
)


def test_words_per_minute() -> None:
    assert words_per_minute(500, 60) == pytest.approx(100)
    assert words_per_minute(10, 0) == math.inf


def test_feasibility_limits() -> None:
    ok = check_total_time(3000, 30 * 60, allow_long_breaks=False)
    assert ok.ok
    assert ok.required_wpm == pytest.approx(20)

    too_fast = check_total_time(10_000, 60, allow_long_breaks=False)
    assert not too_fast.ok
    assert "faster" in too_fast.message

    too_slow = check_total_time(300, 2 * 3600, allow_long_breaks=False)
    assert not too_slow.ok
    assert "allow long breaks" in too_slow.message
    assert check_total_time(300, 2 * 3600, allow_long_breaks=True).ok

    assert not check_total_time(0, 60, allow_long_breaks=False).ok
    assert not check_total_time(100, 0, allow_long_breaks=False).ok
    assert check_total_time(MAX_WPM * 5, 60, allow_long_breaks=False).ok


def test_presets_match_the_documented_ranges() -> None:
    assert DEFAULT_PRESETS[SpeedPreset.LOW] == WpmRange(15, 25)
    assert DEFAULT_PRESETS[SpeedPreset.NORMAL] == WpmRange(30, 40)
    assert DEFAULT_PRESETS[SpeedPreset.HIGH] == WpmRange(50, 65)


def test_preset_target_stays_in_range_and_code_is_slower() -> None:
    rng = random.Random(1)
    normal = DEFAULT_PRESETS[SpeedPreset.NORMAL]
    for _ in range(100):
        seconds = preset_target_seconds(1000, 0, normal, rng)
        assert 1000 / 5 / 40 * 60 <= seconds <= 1000 / 5 / 30 * 60
    text_only = preset_target_seconds(1000, 0, WpmRange(30, 30), rng)
    code_only = preset_target_seconds(0, 1000, WpmRange(30, 30), rng)
    assert code_only > text_only


def test_slot_weights() -> None:
    assert slot_weight("Hi. Yo", 2, code=False) == 6.0
    assert slot_weight("3.14", 1, code=False) == 0.0
    assert slot_weight("a, b", 1, code=False) == 3.0
    assert slot_weight("a b", 1, code=False) == 1.0
    assert slot_weight("a\nb", 1, code=False) == 8.0
    assert slot_weight("a\n\nb", 1, code=False) == 12.0
    code = "if x:\n    y = 1, 2\n"
    assert slot_weight(code, code.index("    y"), code=True) == 0.0
    assert slot_weight(code, code.index(" = "), code=True) == 0.5
    assert slot_weight(code, code.index(","), code=True) == 1.5
    assert slot_weight(code, code.index("y"), code=True) == 0.0


def test_cost_profile_suffix_sums() -> None:
    profile = CostProfile.from_costs([1.0, 2.0, 3.0], [0.5, 0.0, 0.5], [0.0, 1.0, 2.0])
    assert profile.length == 3
    assert profile.key_suffix == (6.0, 5.0, 3.0, 0.0)
    assert profile.pause_suffix == (1.0, 0.5, 0.5, 0.0)
    assert profile.slot_suffix == (3.0, 3.0, 2.0, 0.0)
    with pytest.raises(ValueError, match="same length"):
        CostProfile.from_costs([1.0], [], [])


def test_fixed_pacer_is_neutral() -> None:
    pacer = FixedPacer()
    pacer.update(10, 99.0)
    assert (pacer.key_scale, pacer.pause_scale, pacer.target_seconds) == (1.0, 1.0, None)
    assert pacer.extra_pause(8.0) == 0.0


def flat_profile(
    chars: int, key: float = 0.2, pause: float = 0.05, slot: float = 1.0
) -> CostProfile:
    return CostProfile.from_costs([key] * chars, [pause] * chars, [slot] * chars)


def test_slowing_down_spreads_spare_time_over_slots() -> None:
    profile = flat_profile(100)
    pacer = Pacer(profile, target_seconds=100.0, rng=random.Random(2))
    pacer.update(0, 0.0)
    keys_left, pauses_left = profile.key_suffix[1], profile.pause_suffix[0]
    spare = 100.0 - keys_left - pauses_left
    assert pacer.pause_scale == 1.0
    assert 1.0 < pacer.key_scale <= PacingLimits().key_scale_max
    slowed_keys = keys_left * pacer.key_scale
    mean_extra = sum(pacer.extra_pause(1.0) for _ in range(20_000)) / 20_000
    expected_per_weight = (spare - (slowed_keys - keys_left)) / profile.slot_suffix[0]
    assert mean_extra == pytest.approx(expected_per_weight, rel=0.03)


def test_slow_down_puts_most_spare_time_into_pauses() -> None:
    profile = flat_profile(1000)
    pacer = Pacer(profile, target_seconds=1000.0, rng=random.Random(3))
    pacer.update(0, 0.0)
    keys_left = profile.key_suffix[1]
    key_time_added = keys_left * (pacer.key_scale - 1.0)
    spare = 1000.0 - keys_left - profile.pause_suffix[0]
    assert key_time_added <= PacingLimits().key_share * spare + 1e-9


def test_speeding_up_cuts_pauses_before_keys() -> None:
    profile = flat_profile(100, key=0.2, pause=0.1)
    natural = profile.key_suffix[1] + profile.pause_suffix[0]

    pacer = Pacer(profile, target_seconds=natural - 5.0)
    pacer.update(0, 0.0)
    assert pacer.key_scale == 1.0
    assert pacer.pause_scale < 1.0
    assert pacer.extra_pause(6.0) == 0.0

    pacer = Pacer(profile, target_seconds=natural * 0.5)
    pacer.update(0, 0.0)
    assert pacer.pause_scale == PacingLimits().pause_scale_min
    assert PacingLimits().key_scale_min <= pacer.key_scale < 1.0


def test_scales_never_drop_below_their_floors() -> None:
    pacer = Pacer(flat_profile(50), target_seconds=1.0)
    pacer.update(0, 30.0)
    assert pacer.key_scale == PacingLimits().key_scale_min
    assert pacer.pause_scale == PacingLimits().pause_scale_min


def test_last_slot_absorbs_all_spare_time_without_jitter() -> None:
    profile = CostProfile.from_costs([0.2] * 5, [0.0] * 5, [0.0, 0.0, 6.0, 0.0, 0.0])
    pacer = Pacer(profile, target_seconds=50.0, rng=random.Random(4))
    pacer.update(2, 10.0)
    keys_left = profile.key_suffix[3]
    expected = 50.0 - 10.0 - keys_left * pacer.key_scale
    assert pacer.extra_pause(6.0) == pytest.approx(expected)
    assert pacer.extra_pause(6.0) == pytest.approx(expected)


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("target", [600.0, 1500.0, 3000.0])
def test_closed_loop_lands_on_target_despite_noisy_costs(seed: int, target: float) -> None:
    rng = random.Random(seed)
    chars = 3000
    slots = [1.0 if i % 6 == 5 else 0.0 for i in range(chars)]
    estimated_keys = [0.25] * chars
    estimated_pauses = [0.06] * chars
    pacer = Pacer(CostProfile.from_costs(estimated_keys, estimated_pauses, slots), target, rng=rng)
    elapsed = 0.0
    for index in range(chars):
        elapsed += rng.uniform(0.1, 0.45) * pacer.key_scale
        pacer.update(index, elapsed)
        if rng.random() < 0.03:
            elapsed += rng.uniform(0.5, 4.0) * pacer.pause_scale
        elapsed += pacer.extra_pause(slots[index])
    assert abs(elapsed - target) <= max(0.02 * target, 30.0)
