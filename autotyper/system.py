"""Windows helpers for the UI: keep awake, focus-free windows, notifications, hotkeys.

`Win32System` is Windows only. `NullSystem` does nothing and is used by tests
and on other systems.
"""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Iterable, Sequence
from typing import Any, Protocol

logger = logging.getLogger(__name__)

HOTKEY_TOGGLE = "F9"
HOTKEY_END = "F10"
_FUNCTION_KEYS = {f"F{number}": 0x6F + number for number in range(1, 13)}

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002
_GA_ROOT = 2
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_NIM_ADD = 0
_NIM_MODIFY = 1
_NIM_DELETE = 2
_NIF_ICON = 0x02
_NIF_TIP = 0x04
_NIF_INFO = 0x10
_NIIF_WARNING = 0x02
_IDI_WARNING = 32515


class SystemHooks(Protocol):
    def keep_awake(self, enabled: bool) -> None:
        """Stop the PC from sleeping or blanking the screen while enabled."""
        ...

    def make_no_activate(self, window_id: int) -> None:
        """Keep a window on top and stop clicks on it from taking focus."""
        ...

    def notify(self, title: str, message: str) -> None: ...

    def keys_down(self, names: Iterable[str]) -> set[str]:
        """Which of the named function keys ("F9") are held right now."""
        ...

    def close(self) -> None: ...


class NullSystem:
    """Does nothing; for tests and non-Windows systems."""

    def keep_awake(self, enabled: bool) -> None:
        """Nothing to do."""

    def make_no_activate(self, window_id: int) -> None:
        """Nothing to do."""

    def notify(self, title: str, message: str) -> None:
        """Nothing to do."""

    def keys_down(self, names: Iterable[str]) -> set[str]:
        return set()

    def close(self) -> None:
        """Nothing to do."""


class HotkeyWatcher:
    """Turns polled key states into presses, one per key-down."""

    def __init__(
        self, system: SystemHooks, names: Sequence[str] = (HOTKEY_TOGGLE, HOTKEY_END)
    ) -> None:
        self._system = system
        self._names = tuple(names)
        self._down: set[str] = set()

    def poll(self) -> list[str]:
        down = self._system.keys_down(self._names)
        pressed = [name for name in self._names if name in down and name not in self._down]
        self._down = down
        return pressed


class _NotifyIconData(ctypes.Structure):
    _fields_ = (
        ("cbSize", ctypes.c_uint32),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint32),
        ("uFlags", ctypes.c_uint32),
        ("uCallbackMessage", ctypes.c_uint32),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint32),
        ("dwStateMask", ctypes.c_uint32),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", ctypes.c_uint32),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint32),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", ctypes.c_void_p),
    )


class Win32System:
    """The real helpers. `owner_window_id` is the main window, used for notifications."""

    def __init__(self, owner_window_id: int) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
        kernel32.SetThreadExecutionState.restype = wintypes.DWORD
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = wintypes.SHORT
        user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadIconW.restype = ctypes.c_void_p
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIconData)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self._get_style: Any = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        self._set_style: Any = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        self._get_style.argtypes = [wintypes.HWND, ctypes.c_int]
        self._get_style.restype = ctypes.c_ssize_t
        self._set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self._set_style.restype = ctypes.c_ssize_t
        self._user32: Any = user32
        self._kernel32: Any = kernel32
        self._shell32: Any = shell32
        self._owner = self._root(owner_window_id)
        self._icon_added = False

    def keep_awake(self, enabled: bool) -> None:
        flags = _ES_CONTINUOUS
        if enabled:
            flags |= _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED
        self._kernel32.SetThreadExecutionState(flags)

    def make_no_activate(self, window_id: int) -> None:
        hwnd = self._root(window_id)
        style = int(self._get_style(hwnd, _GWL_EXSTYLE))
        extra = _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST
        self._set_style(hwnd, _GWL_EXSTYLE, style | extra)

    def notify(self, title: str, message: str) -> None:
        data = _NotifyIconData()
        data.cbSize = ctypes.sizeof(_NotifyIconData)
        data.hWnd = self._owner
        data.uID = 1
        data.uFlags = _NIF_ICON | _NIF_TIP | _NIF_INFO
        data.hIcon = self._user32.LoadIconW(None, _IDI_WARNING)
        data.szTip = "AutoTyper"
        data.szInfo = message[:255]
        data.szInfoTitle = title[:63]
        data.dwInfoFlags = _NIIF_WARNING
        action = _NIM_MODIFY if self._icon_added else _NIM_ADD
        if self._shell32.Shell_NotifyIconW(action, ctypes.byref(data)):
            self._icon_added = True
        else:
            logger.warning("Could not show a Windows notification")

    def keys_down(self, names: Iterable[str]) -> set[str]:
        down: set[str] = set()
        for name in names:
            vk = _FUNCTION_KEYS.get(name)
            if vk is not None and self._user32.GetAsyncKeyState(vk) & 0x8000:
                down.add(name)
        return down

    def close(self) -> None:
        self.keep_awake(False)
        if self._icon_added:
            data = _NotifyIconData()
            data.cbSize = ctypes.sizeof(_NotifyIconData)
            data.hWnd = self._owner
            data.uID = 1
            self._shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(data))
            self._icon_added = False

    def _root(self, window_id: int) -> int:
        """The top-level window that owns a Tk widget's window id."""
        root = self._user32.GetAncestor(window_id, _GA_ROOT)
        return int(root) if root else window_id
