"""AutoTyper entry point. Run with `python app.py` on Windows."""

from __future__ import annotations

import logging
import sys

from autotyper.alarm import Alarm, WinsoundPlayer
from autotyper.engine.focus import Win32Desktop
from autotyper.engine.keyboard import Win32Keyboard
from autotyper.runner import Platform
from autotyper.storage.history import HistoryStore
from autotyper.storage.settings import Settings, SettingsStore, app_data_dir
from autotyper.system import Win32System
from autotyper.ui.app import AutoTyperApp, Services


def make_alarm(settings: Settings) -> Alarm:
    return Alarm(
        WinsoundPlayer(), custom_wav=settings.alarm_wav, max_minutes=settings.alarm_max_minutes
    )


def main() -> None:
    if sys.platform != "win32":
        sys.exit("AutoTyper runs on Windows only.")
    folder = app_data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=folder / "autotyper.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    services = Services(
        platform=Platform(Win32Keyboard(), Win32Desktop()),
        settings_store=SettingsStore(),
        history=HistoryStore(),
        alarm_factory=make_alarm,
        system_factory=Win32System,
    )
    AutoTyperApp(services).mainloop()


if __name__ == "__main__":
    main()
