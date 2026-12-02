"""Foreground-window and mouse fail-safe checks behind a small interface."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from typing import Any, Protocol

# Moving the mouse within this many pixels of the main screen's top-left
# corner stops typing.
FAILSAFE_MARGIN = 3


@dataclass(frozen=True)
class WindowInfo:
    """A top-level window. `is_own` marks windows of this app's process."""

    handle: int
    title: str
    is_own: bool = False


class Desktop(Protocol):
    """What the engine needs to know about the desktop before each key."""

    def foreground(self) -> WindowInfo | None: ...

    def cursor_in_failsafe_corner(self) -> bool: ...


class StaticDesktop:
    """A desktop where one window always has focus; used for dry runs."""

    def __init__(self, window: WindowInfo | None = None) -> None:
        self._window = window or WindowInfo(handle=1, title="Dry run")

    def foreground(self) -> WindowInfo | None:
        return self._window

    def cursor_in_failsafe_corner(self) -> bool:
        return False


class Win32Desktop:
    """Reads the foreground window and mouse position. Windows only."""

    def __init__(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        self._user32: Any = user32
        self._pid = os.getpid()

    def foreground(self) -> WindowInfo | None:
        from ctypes import wintypes

        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = int(self._user32.GetWindowTextLengthW(hwnd))
        buffer = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return WindowInfo(handle=int(hwnd), title=buffer.value, is_own=pid.value == self._pid)

    def cursor_in_failsafe_corner(self) -> bool:
        from ctypes import wintypes

        point = wintypes.POINT()
        if not self._user32.GetCursorPos(ctypes.byref(point)):
            return False
        return 0 <= point.x <= FAILSAFE_MARGIN and 0 <= point.y <= FAILSAFE_MARGIN
