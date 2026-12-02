"""Keyboard interface and the Win32 scan-code implementation.

Remote-desktop tools (AnyDesk, RDP, TeamViewer) drop injected virtual-key
events, so `Win32Keyboard` sends hardware scan codes (`KEYEVENTF_SCANCODE`)
that they forward like real key presses.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Any, Protocol

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_INSERT = 0x2D
VK_DELETE = 0x2E

MODIFIER_KEYS = frozenset({VK_SHIFT, VK_CONTROL, VK_MENU})

# Navigation keys share scan codes with the numeric keypad; without the
# extended flag, End with NumLock on would type "1".
_EXTENDED_KEYS = frozenset(
    {
        VK_PRIOR,
        VK_NEXT,
        VK_END,
        VK_HOME,
        VK_LEFT,
        VK_UP,
        VK_RIGHT,
        VK_DOWN,
        VK_INSERT,
        VK_DELETE,
    }
)

_INPUT_KEYBOARD = 1
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008
_MAPVK_VK_TO_VSC_EX = 4

# VkKeyScanW shift-state bits.
_STATE_SHIFT = 0x01
_STATE_CTRL = 0x02
_STATE_ALT = 0x04


@dataclass(frozen=True)
class Chord:
    """A key pressed while `modifiers` are held down, pressed in order."""

    vk: int
    modifiers: tuple[int, ...] = ()

    @property
    def uses_shift(self) -> bool:
        return VK_SHIFT in self.modifiers


class KeyboardError(RuntimeError):
    """A key event could not be sent."""


class Keyboard(Protocol):
    """Sends key events and knows which chord types each character."""

    def chord_for(self, char: str) -> Chord | None:
        """The chord that types `char` on this layout, or None if it can't be typed.

        Only printable characters and spaces are resolved; the engine handles
        newlines and tabs itself.
        """
        ...

    def key_down(self, vk: int) -> None: ...

    def key_up(self, vk: int) -> None: ...


class SilentKeyboard:
    """Resolves characters like `layout` but sends nothing; used for dry runs."""

    def __init__(self, layout: Keyboard) -> None:
        self._layout = layout

    def chord_for(self, char: str) -> Chord | None:
        return self._layout.chord_for(char)

    def key_down(self, vk: int) -> None:
        """Send nothing."""

    def key_up(self, vk: int) -> None:
        """Send nothing."""


# Fixed-width fields mirror the Win32 layout on both 32- and 64-bit Python.
class _KeyboardInput(ctypes.Structure):
    _fields_ = (
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _MouseInput(ctypes.Structure):
    # Unused, but INPUT is sized by its largest union member. SendInput rejects
    # the call when cbSize is wrong, so leaving this out breaks 64-bit Python.
    _fields_ = (
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _InputUnion(ctypes.Union):
    _fields_ = (("ki", _KeyboardInput), ("mi", _MouseInput))


class _Input(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", ctypes.c_uint32), ("u", _InputUnion))


class Win32Keyboard:
    """Sends scan-code key events with `SendInput`. Windows only."""

    def __init__(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        user32.VkKeyScanW.restype = wintypes.SHORT
        user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        user32.MapVirtualKeyW.restype = wintypes.UINT
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        self._user32: Any = user32
        self._scan_codes: dict[int, tuple[int, bool]] = {}

    def chord_for(self, char: str) -> Chord | None:
        if len(char) != 1 or char in "\r\n\t":
            return None
        result = int(self._user32.VkKeyScanW(char))
        if result == -1:
            return None
        vk = result & 0xFF
        state = (result >> 8) & 0xFF
        if state & ~(_STATE_SHIFT | _STATE_CTRL | _STATE_ALT):
            return None
        modifiers: list[int] = []
        if state & _STATE_CTRL:
            modifiers.append(VK_CONTROL)
        if state & _STATE_ALT:
            modifiers.append(VK_MENU)
        if state & _STATE_SHIFT:
            modifiers.append(VK_SHIFT)
        return Chord(vk, tuple(modifiers))

    def key_down(self, vk: int) -> None:
        self._send(vk, up=False)

    def key_up(self, vk: int) -> None:
        self._send(vk, up=True)

    def _scan_code(self, vk: int) -> tuple[int, bool]:
        cached = self._scan_codes.get(vk)
        if cached is not None:
            return cached
        value = int(self._user32.MapVirtualKeyW(vk, _MAPVK_VK_TO_VSC_EX))
        if value == 0:
            raise KeyboardError(f"Virtual key 0x{vk:02X} has no scan code on this layout.")
        extended = vk in _EXTENDED_KEYS or (value >> 8) in (0xE0, 0xE1)
        result = (value & 0xFF, extended)
        self._scan_codes[vk] = result
        return result

    def _send(self, vk: int, *, up: bool) -> None:
        scan, extended = self._scan_code(vk)
        flags = _KEYEVENTF_SCANCODE
        if up:
            flags |= _KEYEVENTF_KEYUP
        if extended:
            flags |= _KEYEVENTF_EXTENDEDKEY
        event = _Input(
            type=_INPUT_KEYBOARD,
            ki=_KeyboardInput(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
        )
        sent = int(self._user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input)))
        if sent != 1:
            raise KeyboardError(
                f"Windows rejected the key event (error {ctypes.get_last_error()}). "
                "If the target window runs as Administrator, run AutoTyper as Administrator too."
            )
