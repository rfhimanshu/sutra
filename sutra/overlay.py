"""Transparent click-through Windows overlay to highlight Photoshop controls/regions."""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from typing import Optional

from sutra.capture import WindowInfo


def clamp_overlay_rect(
    window: WindowInfo,
    x: float,
    y: float,
    w: float,
    h: float,
) -> tuple[int, int, int, int]:
    """Convert normalized [0..1] region into clamped screen coordinates inside window bounds."""
    nx = max(0.0, min(1.0, x))
    ny = max(0.0, min(1.0, y))
    nw = max(0.01, min(1.0 - nx, w))
    nh = max(0.01, min(1.0 - ny, h))
    left = int(window.left + nx * window.width)
    top = int(window.top + ny * window.height)
    width = max(16, int(nw * window.width))
    height = max(16, int(nh * window.height))
    return left, top, width, height


class HighlightOverlay:
    """Click-through always-on-top highlight frame drawn directly over Photoshop."""

    def __init__(self, root: tk.Misc):
        self.root = root
        self._win: Optional[tk.Toplevel] = None
        self._hide_after_id: Optional[str] = None

    def show(self, window: WindowInfo, x: float, y: float, w: float, h: float, label: str = "", duration_ms: int = 5000) -> None:
        left, top, width, height = clamp_overlay_rect(window, x, y, w, h)
        self.hide()

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        transparent_bg = "#010203"
        win.configure(bg=transparent_bg)
        if sys.platform == "win32":
            win.wm_attributes("-transparentcolor", transparent_bg)

        pad_top = 24 if label else 0
        win.geometry(f"{width + 8}x{height + pad_top + 8}+{max(0, left - 4)}+{max(0, top - pad_top - 4)}")

        canvas = tk.Canvas(win, bg=transparent_bg, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        if label:
            canvas.create_rectangle(2, 2, min(width + 6, max(120, len(label) * 8 + 16)), 22, fill="#FF6B00", outline="")
            canvas.create_text(10, 12, text=label, anchor="w", fill="white", font=("Segoe UI", 9, "bold"))
        canvas.create_rectangle(4, pad_top + 4, width + 4, pad_top + height + 4, outline="#FF6B00", width=4)

        if sys.platform == "win32":
            win.update_idletasks()
            try:
                hwnd = int(win.winfo_id())
                GWL_EXSTYLE = -20
                WS_EX_LAYERED = 0x00080000
                WS_EX_TRANSPARENT = 0x00000020
                style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT)
            except Exception:
                pass

        self._win = win
        if duration_ms > 0:
            self._hide_after_id = self.root.after(duration_ms, self.hide)

    def hide(self) -> None:
        if self._hide_after_id is not None:
            try:
                self.root.after_cancel(self._hide_after_id)
            except Exception:
                pass
            self._hide_after_id = None
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
