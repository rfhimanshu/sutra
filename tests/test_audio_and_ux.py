"""Tests for audio RMS metering, mute/PTT/echo guard, greeting/language prompts, and chat vs debug separation."""
from pathlib import Path
import numpy as np

from sutra.agent import EducationalAgent
from sutra.audio import compute_rms_level, fade_out_tail, should_forward_mic
from sutra.config import Settings
from sutra.controller import SutraController
from sutra.db import TutorDatabase
from sutra.lessons import load_all_lessons
from sutra.live_gemini import build_greeting_prompt, build_language_switch_prompt


def test_rms_level_and_fade_out():
    silence = b"\x00\x00" * 320
    loud = (np.full(320, 6000, dtype=np.int16)).tobytes()
    assert compute_rms_level(silence) == 0.0
    assert compute_rms_level(loud) == 1.0
    faded = fade_out_tail(bytearray(loud), samples=64)
    assert len(faded) == 128
    samples = np.frombuffer(faded, dtype=np.int16)
    assert abs(int(samples[-1])) < abs(int(samples[0]))


def test_mic_gating_rules():
    assert should_forward_mic(muted=False, push_to_talk=False, ptt_held=False, echo_guard=False, speaker_active=True) is True
    assert should_forward_mic(muted=True, push_to_talk=False, ptt_held=True, echo_guard=False, speaker_active=False) is False
    assert should_forward_mic(muted=False, push_to_talk=True, ptt_held=False, echo_guard=False, speaker_active=False) is False
    assert should_forward_mic(muted=False, push_to_talk=True, ptt_held=True, echo_guard=False, speaker_active=False) is True
    assert should_forward_mic(muted=False, push_to_talk=False, ptt_held=False, echo_guard=True, speaker_active=True) is False
    assert should_forward_mic(muted=False, push_to_talk=False, ptt_held=False, echo_guard=True, speaker_active=False) is True


def test_greeting_and_language_switch_prompts(tmp_path: Path):
    db = TutorDatabase(tmp_path / "g.db")
    try:
        agent = EducationalAgent(db=db, lessons=load_all_lessons())
        agent.start_lesson("ps_portrait_001")
        en_greet = build_greeting_prompt(agent)
        assert "Photoshop" in en_greet and "Healing Brush" in en_greet
        agent.set_language("hi")
        hi_greet = build_greeting_prompt(agent)
        assert "Photoshop" in hi_greet and "हिंदी" in hi_greet
        assert "Hindi" in build_language_switch_prompt("hi")
        assert "English" in build_language_switch_prompt("en")
    finally:
        db.close()


def test_controller_separates_chat_from_debug_and_tracks_controls(tmp_path: Path):
    chat = []
    debug = []
    vstates = []
    ctrl = SutraController(
        settings=Settings(_env_file=None, db_path=tmp_path / "ux.db", gemini_api_key=""),
        on_chat=lambda role, text, interim: chat.append((role, text, interim)),
        on_debug=debug.append,
        on_voice_state=vstates.append,
    )
    try:
        ctrl.set_muted(True)
        assert ctrl.snapshot()["muted"] is True
        ctrl.set_push_to_talk(True)
        assert ctrl.snapshot()["push_to_talk"] is True
        ctrl.set_echo_guard(True)
        assert ctrl.snapshot()["echo_guard"] is True

        ctrl.simulate_action("selected Clone Stamp", confidence=0.95)
        assert len(chat) == 1 and chat[0][0] == "sutra"
        assert all("[Simulated]" not in msg for _r, msg, _i in chat)
        assert any("[Simulated]" in d for d in debug)
    finally:
        ctrl.shutdown()
