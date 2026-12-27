"""App-scoped Windows window enumeration and capture (privacy-first, in-memory only)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
from dataclasses import dataclass
from typing import Optional

from PIL import Image


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int

    @property
    def bounds(self) -> dict[str, int]:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def list_windows(filter_text: str = "") -> list[WindowInfo]:
    """Enumerate visible top-level Windows matching optional filter text (e.g. 'Photoshop')."""
    if sys.platform != "win32":
        return []
    _enable_dpi_awareness()
    user32 = ctypes.windll.user32
    windows: list[WindowInfo] = []
    needle = filter_text.strip().lower()

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        if needle and needle not in title.lower():
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 100 or h < 100:
            return True
        windows.append(WindowInfo(hwnd=int(hwnd), title=title, left=rect.left, top=rect.top, width=w, height=h))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return windows


def get_window_bounds(hwnd: int) -> Optional[WindowInfo]:
    """Fetch fresh bounds for a specifically authorized window handle (handles resize/move/minimize)."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w < 50 or h < 50:
        return None
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(max(1, length + 1))
    user32.GetWindowTextW(hwnd, buf, max(1, length + 1))
    return WindowInfo(hwnd=hwnd, title=buf.value.strip(), left=rect.left, top=rect.top, width=w, height=h)


def capture_window(hwnd: int) -> Optional[Image.Image]:
    """Capture ONLY the authorized window's bounding box in memory using mss."""
    info = get_window_bounds(hwnd)
    if info is None:
        return None
    import mss

    with mss.mss() as sct:
        shot = sct.grab(info.bounds)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
