"""Shared look: one accent color, rounded corners, fonts and status colors."""

from __future__ import annotations

import customtkinter as ctk

RADIUS = 10
PAD = 8
SMALL_PAD = 4

ACCENT_THEME = "blue"

# (light mode, dark mode) pairs.
OK_COLOR = ("#15803d", "#4ade80")
WARNING_COLOR = ("#b45309", "#fbbf24")
ERROR_COLOR = ("#b91c1c", "#f87171")
MUTED_COLOR = ("#4b5563", "#9ca3af")
SELECTED_COLOR = ("#dbeafe", "#1e3a5f")

HIDDEN_HIGHLIGHT = "#fde68a"
BLOCKING_HIGHLIGHT = "#fca5a5"
SPACE_HIGHLIGHT = "#e5e7eb"
TAB_HIGHLIGHT = "#bfdbfe"


def text_font() -> ctk.CTkFont:
    return ctk.CTkFont(family="Segoe UI", size=13)


def mono_font() -> ctk.CTkFont:
    return ctk.CTkFont(family="Consolas", size=13)


def title_font() -> ctk.CTkFont:
    return ctk.CTkFont(family="Segoe UI", size=15, weight="bold")


def small_font() -> ctk.CTkFont:
    return ctk.CTkFont(family="Segoe UI", size=12)
