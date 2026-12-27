"""End-to-end SPEC-001 Phase 10 demo loop and overlay clamping tests."""
from pathlib import Path
from sutra.capture import WindowInfo
from sutra.config import Settings
from sutra.controller import SutraController
from sutra.overlay import clamp_overlay_rect


def test_phase_10_demo_loop_end_to_end(tmp_path: Path):
    events = []
    settings = Settings(_env_file=None, db_path=tmp_path / "demo.db", gemini_api_key="")
    ctrl = SutraController(settings=settings, on_log=events.append)
    try:
        ctrl.set_language("hi")
        r1 = ctrl.simulate_action("selected Clone Stamp tool", confidence=0.94)
        assert r1["outcome"] == "mistake"
        r2 = ctrl.simulate_action("selected Healing Brush", confidence=0.52)
        assert r2["outcome"] == "uncertain"
        r3 = ctrl.simulate_action("selected Healing Brush", confidence=0.95)
        assert r3["outcome"] == "correct"
        r4 = ctrl.simulate_action("brush size appropriate, hardness 30", confidence=0.92)
        assert r4["outcome"] == "correct"
        r5 = ctrl.simulate_action("applied healing, blemish reduced naturally", confidence=0.93)
        assert r5["outcome"] == "correct"

        snap = ctrl.snapshot()
        assert snap["lesson"]["completed"] is True
        assert len(snap["learner"]["skills"]) == 3
        assert len(snap["learner"]["recent_mistakes"]) == 1
        assert snap["learner"]["recent_mistakes"][0]["resolution"] == "corrected_on_retry"

        ctrl.reset_learner_data()
        after = ctrl.snapshot()
        assert after["lesson"]["step_index"] == 0
        assert after["learner"]["recent_mistakes"] == []
    finally:
        ctrl.shutdown()


def test_overlay_bounds_clamp_inside_window():
    win = WindowInfo(hwnd=1, title="Adobe Photoshop 2025", left=100, top=50, width=1000, height=800)
    left, top, w, h = clamp_overlay_rect(win, 0.9, 0.9, 0.5, 0.5)
    assert left == 1000 and top == 770
    assert left + w <= win.left + win.width
    assert top + h <= win.top + win.height
