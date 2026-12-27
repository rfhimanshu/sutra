"""Tests for SPEC-001 SQLite schema, all 12 agent tools, confidence policy, and Photoshop mistake recovery."""
from pathlib import Path
from sutra.agent import EducationalAgent, SPEC_TOOL_NAMES
from sutra.db import TutorDatabase
from sutra.lessons import load_all_lessons


def make_agent(tmp_path: Path):
    db = TutorDatabase(tmp_path / "test.db")
    highlights = []
    agent = EducationalAgent(
        db=db,
        lessons=load_all_lessons(),
        confidence_threshold=0.70,
        on_highlight=lambda x, y, w, h, lbl: highlights.append((x, y, w, h, lbl)),
    )
    agent.start_lesson("ps_portrait_001")
    return db, agent, highlights


def test_all_12_spec_tools_execute(tmp_path: Path):
    db, agent, highlights = make_agent(tmp_path)
    try:
        assert len(SPEC_TOOL_NAMES) == 12
        assert agent.execute_tool("get_lesson_state")["lesson_id"] == "ps_portrait_001"
        assert agent.execute_tool("get_learner_state")["learner_id"] == "default"
        assert agent.execute_tool("record_observation", {"observation_type": "ui_action", "summary": "opened tool", "confidence": 0.9})["id"].startswith("obs_")
        assert agent.execute_tool("record_mistake", {"expected_action": "select Healing Brush", "observed_action": "selected Clone Stamp", "confidence": 0.95})["id"].startswith("msk_")
        assert agent.execute_tool("update_mastery", {"skill_id": "select_tool", "delta": 0.25})["mastery"] == 0.25
        assert agent.execute_tool("request_observation", {"reason": "verify"})["status"] == "observation_requested"
        assert agent.execute_tool("change_difficulty", {"level": "intermediate"})["difficulty"] == "intermediate"
        assert agent.execute_tool("highlight_region", {"x": 0.01, "y": 0.25, "w": 0.04, "h": 0.06, "label": "Healing Brush"})["status"] == "highlighted"
        assert len(highlights) == 1
        assert "Healing Brush" in agent.execute_tool("repeat_instruction")["instruction"]
        assert agent.execute_tool("pause_tutor", {"paused": True})["status"] == "paused"
        assert agent.execute_tool("pause_tutor", {"paused": False})["status"] == "active"
        assert agent.execute_tool("mark_step_complete")["status"] == "completed"
        assert agent.execute_tool("advance_lesson")["lesson_id"] == "ps_portrait_001"
    finally:
        db.close()


def test_low_confidence_hedges_instead_of_scolding(tmp_path: Path):
    db, agent, _ = make_agent(tmp_path)
    try:
        res = agent.evaluate_observation("Clone Stamp", confidence=0.45)
        assert res["outcome"] == "uncertain"
        assert "not fully certain" in res["guidance"].lower()
        assert db.list_mistakes("default") == []
    finally:
        db.close()


def test_deliberate_clone_stamp_mistake_then_retry_in_hindi(tmp_path: Path):
    db, agent, highlights = make_agent(tmp_path)
    try:
        agent.set_language("hi")
        mistake = agent.evaluate_observation("selected Clone Stamp", confidence=0.94)
        assert mistake["outcome"] == "mistake"
        assert "Clone Stamp" in mistake["guidance"] and "Healing Brush" in mistake["guidance"]
        assert len(highlights) == 1
        assert len(db.list_mistakes("default", "ps_portrait_001")) == 1

        corrected = agent.evaluate_observation("selected Healing Brush", confidence=0.95)
        assert corrected["outcome"] == "correct"
        mistakes = db.list_mistakes("default", "ps_portrait_001")
        assert mistakes[0]["resolution"] == "corrected_on_retry"
        assert agent.get_lesson_state()["step_index"] == 1
    finally:
        db.close()
