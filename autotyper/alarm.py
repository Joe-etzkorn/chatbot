"""Local alarm and alert sounds.

The sounds are generated in pure Python. Playback goes through `winsound`, so
it only works on Windows; it plays on this PC's speakers, never on the remote
side of AnyDesk or RDP.
"""

from __future__ import annotations

import logging
import math
import tempfile
import threading
import wave
from array import array
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

RATE = 44100
_RAMP_CYCLES = 16
_PEAK = 30000


def alarm_cycle(volume: float) -> array[int]:
    """One alarm-clock cycle: four short beeps, then a gap."""
    samples: array[int] = array("h")
    beep = int(RATE * 0.10)
    for _ in range(4):
        for index in range(beep):
            moment = index / RATE
            envelope = min(1.0, index / (0.005 * RATE), (beep - index) / (0.015 * RATE))
            tone = (
                math.sin(2 * math.pi * 1046.5 * moment)
                + 0.5 * math.sin(2 * math.pi * 2093.0 * moment)
                + 0.25 * math.sin(2 * math.pi * 3139.5 * moment)
            ) / 1.75
            samples.append(int(tone * envelope * volume * _PEAK))
        samples.extend([0] * int(RATE * 0.06))
    samples.extend([0] * int(RATE * 0.50))
    return samples


def alarm_ramp() -> array[int]:
    """About 18 seconds rising from soft to full volume."""
    samples: array[int] = array("h")
    for cycle in range(_RAMP_CYCLES):
        samples.extend(alarm_cycle(0.35 + 0.65 * cycle / (_RAMP_CYCLES - 1)))
    return samples


def alert_tone() -> array[int]:
    """A short two-note chime for "typing stopped"."""
    samples: array[int] = array("h")
    for frequency in (880.0, 660.0):
        length = int(RATE * 0.15)
        for index in range(length):
            envelope = min(1.0, index / (0.01 * RATE), (length - index) / (0.03 * RATE))
            value = math.sin(2 * math.pi * frequency * index / RATE)
            samples.append(int(value * envelope * 0.6 * _PEAK))
        samples.extend([0] * int(RATE * 0.04))
    return samples


def write_wav(path: Path, samples: array[int]) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(RATE)
        stream.writeframes(samples.tobytes())


class SoundPlayer(Protocol):
    def play(self, path: Path, *, loop: bool) -> None:
        """Start playing `path` without blocking."""
        ...

    def silence(self) -> None: ...


class WinsoundPlayer:
    """Plays WAV files asynchronously with `winsound`. Windows only."""

    def play(self, path: Path, *, loop: bool) -> None:
        import winsound

        flags = winsound.SND_FILENAME | winsound.SND_ASYNC
        if loop:
            flags |= winsound.SND_LOOP
        winsound.PlaySound(str(path), flags)

    def silence(self) -> None:
        import winsound

        winsound.PlaySound(None, 0)


class Alarm:
    """Rings soft to loud, then loops until stopped or `max_minutes` pass.

    A custom WAV file, when given, loops from the start instead.
    """

    def __init__(
        self,
        player: SoundPlayer,
        *,
        folder: Path | None = None,
        custom_wav: str = "",
        max_minutes: float = 30.0,
    ) -> None:
        self._player = player
        self._folder = folder or Path(tempfile.gettempdir()) / "AutoTyper"
        self._custom_wav = custom_wav
        self._max_seconds = max_minutes * 60
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.ramp_seconds = len(alarm_ramp()) / RATE

    @property
    def ramp_path(self) -> Path:
        return self._folder / "alarm_ramp.wav"

    @property
    def loop_path(self) -> Path:
        return self._folder / "alarm_loop.wav"

    @property
    def alert_path(self) -> Path:
        return self._folder / "alert.wav"

    @property
    def ringing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def prepare(self) -> None:
        """Write the sound files ahead of time so starting is instant."""
        self._folder.mkdir(parents=True, exist_ok=True)
        if not self.ramp_path.exists():
            write_wav(self.ramp_path, alarm_ramp())
        if not self.loop_path.exists():
            loop: array[int] = array("h")
            for _ in range(4):
                loop.extend(alarm_cycle(1.0))
            write_wav(self.loop_path, loop)
        if not self.alert_path.exists():
            write_wav(self.alert_path, alert_tone())

    def start(self) -> None:
        if self.ringing:
            return
        self.prepare()
        self._stop.clear()
        self._thread = threading.Thread(target=self._ring, name="alarm", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def alert(self) -> None:
        """Play the short "typing stopped" chime unless the alarm is ringing."""
        if self.ringing:
            return
        self.prepare()
        self._play(self.alert_path, loop=False)

    def _ring(self) -> None:
        waited = 0.0
        if self._custom_wav:
            self._play(Path(self._custom_wav), loop=True)
        else:
            self._play(self.ramp_path, loop=False)
            waited = min(self.ramp_seconds, self._max_seconds)
            if not self._stop.wait(waited) and waited < self._max_seconds:
                self._play(self.loop_path, loop=True)
        self._stop.wait(max(0.0, self._max_seconds - waited))
        self._player.silence()

    def _play(self, path: Path, *, loop: bool) -> None:
        try:
            self._player.play(path, loop=loop)
        except (OSError, RuntimeError):
            logger.exception("Could not play %s", path)
