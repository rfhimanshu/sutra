"""Tests for offline bug fixes: negation guard, question routing, 3-zone diffing, and Ollama VLM parser."""
from pathlib import Path
import numpy as np
from PIL import Image

from sutra.agent import EducationalAgent
from sutra.change_detector import FrameChangeDetector
from sutra.config import Settings
from sutra.controller import SutraController
from sutra.db import TutorDatabase
from sutra.lessons import load_all_lessons
from sutra.live_local import OllamaLocalVision


def test_negation_does_not_mark_step_complete(tmp_path: Path):
    db = TutorDatabase(tmp_path / "neg.db")
    try:
        agent = EducationalAgent(db=db, lessons=load_all_lessons())
        agent.start_lesson("ps_portrait_001")
        res = agent.evaluate_observation("I did not select healing brush", confidence=0.95)
        assert res["outcome"] != "correct"
        assert agent.get_lesson_state()["step_index"] == 0

        res_hi = agent.evaluate_observation("मैंने healing brush नहीं चुना", confidence=0.95)
        assert res_hi["outcome"] != "correct"
        assert agent.get_lesson_state()["step_index"] == 0
    finally:
        db.close()


def test_offline_question_never_completes_step(tmp_path: Path):
    chat = []
    ctrl = SutraController(
        settings=Settings(_env_file=None, db_path=tmp_path / "q.db", gemini_api_key=""),
        on_chat=lambda role, text, _i: chat.append((role, text)),
    )
    try:
        # Advance to Step 2 where "hardness" is a required keyword
        ctrl.simulate_action("selected Healing Brush", confidence=0.95)
        assert ctrl.snapshot()["lesson"]["step_index"] == 1

        ctrl.send_user_text("What does hardness do?")
        assert ctrl.snapshot()["lesson"]["step_index"] == 1
        assert "offline" in chat[-1][1].lower()
    finally:
        ctrl.shutdown()


def test_three_zone_detector_catches_small_toolbar_icon_change():
    det = FrameChangeDetector(threshold=0.04, cooldown_seconds=1.0, max_frame_edge=640)
    base = np.full((720, 1280, 3), 30, dtype=np.uint8)
    assert det.process(Image.fromarray(base), now=1.0) is not None

    # Change ONLY a small patch inside the left Photoshop toolbar (~2% of total image area).
    edited = base.copy()
    edited[150:400, 10:60] = 240
    ev = det.process(Image.fromarray(edited), now=2.5)
    assert ev is not None
    assert ev.zone == "toolbar"


def test_ollama_local_vision_parse_response():
    raw = '```json\n{"observed_action": "selected Healing Brush", "confidence": 0.91, "explanation": "Band-aid icon active"}\n```'
    parsed = OllamaLocalVision.parse_response(raw)
    assert parsed is not None
    assert parsed.observed_action == "selected Healing Brush"
    assert parsed.confidence == 0.91
    assert OllamaLocalVision.parse_response("not json at all") is None
