"""Tests for local frame change detection, debounce cooldown, ROI cropping, and budget cap."""
import numpy as np
from PIL import Image
from sutra.change_detector import FrameChangeDetector


def solid_image(color: tuple[int, int, int], size=(1280, 720)) -> Image.Image:
    arr = np.full((size[1], size[0], 3), color, dtype=np.uint8)
    return Image.fromarray(arr)


def test_skips_identical_frames_and_respects_cooldown_and_cap():
    det = FrameChangeDetector(threshold=0.04, cooldown_seconds=2.0, max_frames_per_session=2, max_frame_edge=640)
    black = solid_image((0, 0, 0))
    white = solid_image((255, 255, 255))

    e1 = det.process(black, now=1.0)
    assert e1 is not None and e1.width == 640 and e1.reason == "initial_frame"

    assert det.process(black, now=1.5) is None
    assert det.process(white, now=1.8) is None  # blocked by cooldown

    e2 = det.process(white, now=3.5)
    assert e2 is not None and e2.frame_index == 2

    # Session budget cap hit
    assert det.process(black, now=10.0) is None
    assert det.frames_sent == 2
    assert det.frames_skipped == 3


def test_roi_crop_shrinks_output_dimensions():
    det = FrameChangeDetector(max_frame_edge=1024)
    img = solid_image((100, 120, 140), size=(1000, 800))
    ev = det.process(img, force=True, roi=(0.0, 0.0, 0.25, 0.50), now=1.0)
    assert ev is not None
    assert ev.width == 250 and ev.height == 400
