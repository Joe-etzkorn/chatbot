import time
import wave
from collections.abc import Callable, Iterable
from pathlib import Path

from autotyper.alarm import (
    RATE,
    Alarm,
    alarm_cycle,
    alarm_ramp,
    alert_tone,
    write_wav,
)
from autotyper.system import HOTKEY_END, HOTKEY_TOGGLE, HotkeyWatcher, NullSystem


class FakePlayer:
    def __init__(self) -> None:
        self.played: list[tuple[str, bool]] = []
        self.silenced = 0

    def play(self, path: Path, *, loop: bool) -> None:
        self.played.append((path.name, loop))

    def silence(self) -> None:
        self.silenced += 1


def wait_until(condition: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def test_sounds_stay_within_sample_range() -> None:
    for samples in (alarm_cycle(1.0), alarm_ramp(), alert_tone()):
        assert max(samples) <= 30000
        assert min(samples) >= -30000
    assert max(alarm_cycle(0.5)) < max(alarm_cycle(1.0))
    assert 15 < len(alarm_ramp()) / RATE < 20


def test_write_wav_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "beep.wav"
    samples = alert_tone()
    write_wav(path, samples)
    with wave.open(str(path), "rb") as stream:
        assert stream.getframerate() == RATE
        assert stream.getnframes() == len(samples)


def test_alarm_ramps_then_loops_until_stopped(tmp_path: Path) -> None:
    player = FakePlayer()
    alarm = Alarm(player, folder=tmp_path)
    alarm.ramp_seconds = 0.05
    alarm.start()
    assert alarm.ringing
    wait_until(lambda: len(player.played) == 2)
    assert player.played == [("alarm_ramp.wav", False), ("alarm_loop.wav", True)]
    alarm.alert()
    assert len(player.played) == 2
    alarm.stop()
    assert not alarm.ringing
    assert player.silenced == 1
    assert {p.name for p in tmp_path.iterdir()} == {"alarm_ramp.wav", "alarm_loop.wav", "alert.wav"}


def test_alarm_stops_by_itself_after_the_maximum(tmp_path: Path) -> None:
    player = FakePlayer()
    alarm = Alarm(player, folder=tmp_path, max_minutes=0.002)
    alarm.start()
    wait_until(lambda: not alarm.ringing)
    assert player.played == [("alarm_ramp.wav", False)]
    assert player.silenced == 1


def test_custom_wav_loops_from_the_start(tmp_path: Path) -> None:
    player = FakePlayer()
    alarm = Alarm(player, folder=tmp_path, custom_wav=str(tmp_path / "mine.wav"))
    alarm.start()
    wait_until(lambda: bool(player.played))
    assert player.played == [("mine.wav", True)]
    alarm.stop()


def test_alert_plays_the_chime(tmp_path: Path) -> None:
    player = FakePlayer()
    Alarm(player, folder=tmp_path).alert()
    assert player.played == [("alert.wav", False)]


def test_hotkey_watcher_reports_each_press_once() -> None:
    class Keys(NullSystem):
        def __init__(self) -> None:
            self.down: set[str] = set()

        def keys_down(self, names: Iterable[str]) -> set[str]:
            return set(self.down)

    keys = Keys()
    watcher = HotkeyWatcher(keys)
    assert watcher.poll() == []
    keys.down = {HOTKEY_TOGGLE}
    assert watcher.poll() == [HOTKEY_TOGGLE]
    assert watcher.poll() == []
    keys.down = {HOTKEY_TOGGLE, HOTKEY_END}
    assert watcher.poll() == [HOTKEY_END]
    keys.down = set()
    assert watcher.poll() == []
    keys.down = {HOTKEY_TOGGLE}
    assert watcher.poll() == [HOTKEY_TOGGLE]


def test_null_system_does_nothing() -> None:
    system = NullSystem()
    system.keep_awake(True)
    system.make_no_activate(1)
    system.notify("t", "m")
    system.close()
    assert system.keys_down(["F9"]) == set()
