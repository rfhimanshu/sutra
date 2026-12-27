"""Local event-driven, 3-zone Photoshop change detector (in-memory only, never saves to disk)."""
from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np
from PIL import Image


# Normalized Photoshop UI zones so small toolbar/options edits never get washed out by canvas size.
PHOTOSHOP_ZONES: dict[str, tuple[float, float, float, float]] = {
    "toolbar": (0.0, 0.08, 0.06, 0.84),
    "options_bar": (0.0, 0.0, 1.0, 0.09),
    "canvas": (0.06, 0.09, 0.78, 0.85),
}


@dataclass
class ChangeEvent:
    diff_score: float
    jpeg_bytes: bytes
    width: int
    height: int
    reason: str
    frame_index: int
    zone: str = "canvas"


class FrameChangeDetector:
    """Compares downsampled grayscale frames across Photoshop UI zones in memory only."""

    def __init__(
        self,
        threshold: float = 0.035,
        cooldown_seconds: float = 2.0,
        max_frame_edge: int = 1024,
        jpeg_quality: int = 72,
        max_frames_per_session: int = 180,
        zone_threshold_scale: float = 0.65,
    ):
        self.threshold = threshold
        self.zone_threshold_scale = zone_threshold_scale
        self.cooldown_seconds = cooldown_seconds
        self.max_frame_edge = max_frame_edge
        self.jpeg_quality = jpeg_quality
        self.max_frames_per_session = max_frames_per_session
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_sent_at: float = 0.0
        self.frames_sent: int = 0
        self.frames_skipped: int = 0

    def reset(self) -> None:
        self._prev_thumb = None
        self._last_sent_at = 0.0
        self.frames_sent = 0
        self.frames_skipped = 0

    def _thumbnail(self, img: Image.Image) -> np.ndarray:
        small = img.convert("L").resize((128, 72), Image.Resampling.BILINEAR)
        return np.asarray(small, dtype=np.float32) / 255.0

    def _zone_diffs(self, prev: np.ndarray, curr: np.ndarray) -> tuple[str, float]:
        h, w = curr.shape
        best_zone = "canvas"
        best_score = float(np.mean(np.abs(curr - prev)))
        for name, (zx, zy, zw, zh) in PHOTOSHOP_ZONES.items():
            x0, x1 = max(0, int(zx * w)), max(1, min(w, int((zx + zw) * w)))
            y0, y1 = max(0, int(zy * h)), max(1, min(h, int((zy + zh) * h)))
            score = float(np.mean(np.abs(curr[y0:y1, x0:x1] - prev[y0:y1, x0:x1])))
            if name in ("toolbar", "options_bar"):
                # Small control bars carry high instructional signal even with tiny pixel area.
                if score >= self.threshold * self.zone_threshold_scale and score >= best_score:
                    best_zone, best_score = name, score
            elif score > best_score:
                best_zone, best_score = name, score
        return best_zone, best_score

    def _encode_jpeg(self, img: Image.Image, roi: tuple[float, float, float, float] | None = None) -> tuple[bytes, int, int]:
        working = img
        if roi is not None:
            rx, ry, rw, rh = roi
            w, h = img.size
            left = max(0, min(w - 1, int(rx * w)))
            top = max(0, min(h - 1, int(ry * h)))
            right = max(left + 1, min(w, int((rx + rw) * w)))
            bottom = max(top + 1, min(h, int((ry + rh) * h)))
            working = img.crop((left, top, right, bottom))

        w, h = working.size
        longest = max(w, h)
        if longest > self.max_frame_edge:
            scale = self.max_frame_edge / float(longest)
            working = working.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        working.convert("RGB").save(buf, format="JPEG", quality=self.jpeg_quality, optimize=True)
        return buf.getvalue(), working.size[0], working.size[1]

    def process(
        self,
        img: Image.Image,
        force: bool = False,
        reason: str = "visual_change",
        roi: tuple[float, float, float, float] | None = None,
        now: float | None = None,
    ) -> Optional[ChangeEvent]:
        ts = time.monotonic() if now is None else now
        if self.frames_sent >= self.max_frames_per_session:
            self.frames_skipped += 1
            return None

        thumb = self._thumbnail(img)
        if self._prev_thumb is None:
            diff_score = 1.0
            zone = "initial_frame"
            first_frame = True
        else:
            zone, diff_score = self._zone_diffs(self._prev_thumb, thumb)
            first_frame = False

        effective_threshold = (
            self.threshold * self.zone_threshold_scale if zone in ("toolbar", "options_bar") else self.threshold
        )
        cooled_down = first_frame or (ts - self._last_sent_at) >= self.cooldown_seconds
        should_send = force or first_frame or (diff_score >= effective_threshold and cooled_down)
        if not should_send:
            self.frames_skipped += 1
            return None

        self._prev_thumb = thumb
        self._last_sent_at = ts
        self.frames_sent += 1
        jpeg, w, h = self._encode_jpeg(img, roi=roi)
        return ChangeEvent(
            diff_score=round(diff_score, 4),
            jpeg_bytes=jpeg,
            width=w,
            height=h,
            reason="initial_frame" if first_frame and not force else reason,
            frame_index=self.frames_sent,
            zone="requested" if force and not first_frame else zone,
        )
