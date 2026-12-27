"""Session controller separating clean conversation captions from technical diagnostics."""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Callable, Optional

from sutra.agent import EducationalAgent
from sutra.audio import AudioIO
from sutra.capture import WindowInfo, capture_window, get_window_bounds, list_windows
from sutra.change_detector import FrameChangeDetector
from sutra.config import Settings
from sutra.db import TutorDatabase
from sutra.lessons import load_all_lessons, localized_text
from sutra.live_gemini import GeminiLiveSession
from sutra.live_local import OllamaLocalVision


class SutraController:
    """Headless orchestrator driving both the floating Photoshop companion and automated tests."""

    def __init__(
        self,
        settings: Settings | None = None,
        on_chat: Callable[[str, str, bool], None] | None = None,
        on_debug: Callable[[str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        on_state: Callable[[dict], None] | None = None,
        on_voice_state: Callable[[str], None] | None = None,
        on_mic_level: Callable[[float], None] | None = None,
        on_highlight: Callable[[Optional[WindowInfo], float, float, float, float, str], None] | None = None,
    ):
        self.settings = settings or Settings()
        self.on_chat = on_chat or (lambda _role, _text, _interim: None)
        self.on_debug = on_debug or on_log or (lambda _msg: None)
        self.on_state = on_state or (lambda _state: None)
        self.on_voice_state = on_voice_state or (lambda _v: None)
        self.on_mic_level = on_mic_level or (lambda _lvl: None)
        self.on_highlight = on_highlight

        self.db = TutorDatabase(self.settings.db_path)
        self.lessons = load_all_lessons()
        self.authorized_window: Optional[WindowInfo] = None
        self.detector = FrameChangeDetector(
            threshold=self.settings.change_threshold,
            cooldown_seconds=self.settings.change_cooldown_seconds,
            max_frame_edge=self.settings.max_frame_edge,
            jpeg_quality=self.settings.jpeg_quality,
            max_frames_per_session=self.settings.max_frames_per_session,
        )
        self.agent = EducationalAgent(
            db=self.db,
            lessons=self.lessons,
            confidence_threshold=self.settings.confidence_threshold,
            on_highlight=self._handle_highlight,
            on_pause=self._handle_pause,
            on_request_observation=self._handle_request_observation,
        )
        self.agent.set_language(self.settings.default_language)
        if "ps_portrait_001" in self.lessons:
            self.agent.start_lesson("ps_portrait_001")

        self._capturing = False
        self._capture_thread: Optional[threading.Thread] = None
        self._live_thread: Optional[threading.Thread] = None
        self._live_session: Optional[GeminiLiveSession] = None
        self._local_vlm: Optional[OllamaLocalVision] = None
        self._audio: Optional[AudioIO] = None
        self._force_next_frame = False
        self.mode: str = "offline_demo"
        self.voice_state: str = "idle"
        self.muted: bool = False
        self.push_to_talk: bool = False
        self.echo_guard: bool = False

    def _set_voice_state(self, state: str) -> None:
        if state == "listening" and self.muted:
            state = "muted"
        self.voice_state = state
        self.on_voice_state(state)

    def _handle_highlight(self, x: float, y: float, w: float, h: float, label: str) -> None:
        win = get_window_bounds(self.authorized_window.hwnd) if self.authorized_window else None
        if self.on_highlight:
            self.on_highlight(win or self.authorized_window, x, y, w, h, label)
        self.on_debug(f"[Highlight] {label or 'region'} ({x:.2f},{y:.2f} {w:.2f}x{h:.2f})")

    def _handle_pause(self, paused: bool, reason: str) -> None:
        self.on_debug(f"[Tutor] {'Paused' if paused else 'Resumed'} ({reason})")
        self._set_voice_state("paused" if paused else ("listening" if self._capturing else "idle"))
        self._emit_state()

    def _handle_request_observation(self, _reason: str) -> None:
        self._force_next_frame = True

    def list_target_windows(self, only_photoshop: bool = True) -> list[WindowInfo]:
        return list_windows(self.settings.target_app_filter if only_photoshop else "")

    def authorize_window(self, window: WindowInfo) -> None:
        self.authorized_window = window
        self.on_debug(f"[Consent] Authorized window: {window.title} ({window.width}x{window.height})")
        self._emit_state()

    def auto_start_photoshop(self) -> tuple[bool, str]:
        """1-click UX: auto-find open Photoshop window and start tutoring immediately."""
        if self._capturing:
            return True, "Already running"
        ps_wins = self.list_target_windows(only_photoshop=True)
        if not ps_wins:
            msg = (
                "कृपया पहले Adobe Photoshop खोलें, फिर Start Tutoring दबाएँ।"
                if self.agent.language == "hi"
                else "Open Adobe Photoshop first, then click Start Tutoring (or open Details to test offline)."
            )
            self.on_chat("sutra", msg, False)
            return False, msg
        self.authorize_window(ps_wins[0])
        self.start_session(use_live_api=True)
        return True, f"Watching {ps_wins[0].title}"

    def set_language(self, lang: str) -> None:
        self.agent.set_language(lang)
        self.on_debug(f"[Language] Switched to {'Hindi' if lang == 'hi' else 'English'}")
        if self._live_session and self._live_session.connected:
            self._live_session.switch_language(lang)
        else:
            step = self.agent.get_lesson_state().get("current_step")
            if step:
                self.on_chat("sutra", step["instruction"], False)
        self._emit_state()

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        if self._audio:
            self._audio.muted = self.muted
        if self.muted:
            self.on_mic_level(0.0)
        if self._capturing:
            self._set_voice_state("muted" if self.muted else "listening")
        self._emit_state()

    def set_push_to_talk(self, enabled: bool) -> None:
        self.push_to_talk = bool(enabled)
        if self._audio:
            self._audio.push_to_talk = self.push_to_talk
            if not enabled:
                self._audio.ptt_held = False
        self.on_debug(f"[Audio] Push-to-talk {'enabled (hold Space)' if enabled else 'disabled (hands-free)'}")
        self._emit_state()

    def set_ptt_held(self, held: bool) -> None:
        if self._audio:
            self._audio.ptt_held = bool(held)

    def set_echo_guard(self, enabled: bool) -> None:
        self.echo_guard = bool(enabled)
        if self._audio:
            self._audio.echo_guard = self.echo_guard
        self.on_debug(f"[Audio] Laptop speaker echo guard {'ON' if enabled else 'OFF (headphones mode)'}")
        self._emit_state()

    def interrupt_tutor(self) -> None:
        """Stop tutor playback immediately without ending the session."""
        if self._audio:
            self._audio.flush_output()
        if self._capturing:
            self._set_voice_state("muted" if self.muted else "listening")
        self.on_debug("[Barge-in] Playback stopped by user.")

    def repeat_step(self) -> None:
        res = self.agent.repeat_instruction()
        msg = res.get("instruction", "")
        if self._live_session and self._live_session.connected:
            self._live_session.enqueue_text(f"Please briefly repeat the current step instruction: {msg}")
        else:
            self.on_chat("sutra", msg, False)

    def show_current_hint(self) -> None:
        """Highlight the expected Photoshop region for the active step."""
        step = self.agent._current_step()
        if step is None:
            return
        mistakes = step.get("evaluation_rules", {}).get("known_mistakes", [])
        if mistakes and "highlight" in mistakes[0]:
            h = mistakes[0]["highlight"]
            self.agent.highlight_region(h["x"], h["y"], h["w"], h["h"], h.get("label", step["expected_action"]))
        else:
            self.agent.highlight_region(0.01, 0.25, 0.04, 0.06, step["expected_action"])

    def start_session(self, use_live_api: bool = True) -> None:
        if self._capturing:
            return
        if self.authorized_window is None:
            self.on_debug("[Consent] Select and authorize a Photoshop window first.")
            return

        self.detector.reset()
        self.agent.paused = False
        self._capturing = True

        if use_live_api and self.settings.has_live_key:
            self.mode = "gemini_live"
            self._start_live()
        else:
            local_vlm = OllamaLocalVision()
            if local_vlm.is_available():
                self._local_vlm = local_vlm
                self.mode = "local_vlm"
                self.on_debug(f"[Session] Offline local VLM active ({local_vlm.model} via Ollama).")
            else:
                self._local_vlm = None
                self.mode = "local_capture_only"
                reason = "GEMINI_API_KEY unset" if use_live_api else "offline mode selected"
                self.on_debug(f"[Session] No vision backend attached ({reason}; install Ollama qwen2.5vl:3b for offline vision).")
            step = self.agent.get_lesson_state().get("current_step")
            if step:
                self.on_chat("sutra", step["instruction"], False)
            self._set_voice_state("listening")

        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._capture_thread.start()
        self._emit_state()

    def _start_live(self) -> None:
        self._audio = AudioIO(
            on_mic_pcm=self._on_mic_pcm,
            on_level=self.on_mic_level,
        )
        self._audio.muted = self.muted
        self._audio.push_to_talk = self.push_to_talk
        self._audio.echo_guard = self.echo_guard

        self._live_session = GeminiLiveSession(
            settings=self.settings,
            agent=self.agent,
            on_audio_out=self._audio.push_audio,
            on_tutor_caption=lambda text, _raw: self.on_chat("sutra", text, False),
            on_user_caption=lambda text, interim: self.on_chat("you", text, interim),
            on_interrupted=self._on_interrupted,
            on_state=self._set_voice_state,
            on_debug=self.on_debug,
        )
        try:
            self._audio.start()
        except Exception as exc:
            self.on_debug(f"[Audio] Mic/speaker unavailable: {exc} (continuing without audio)")
        self._live_thread = threading.Thread(target=lambda: asyncio.run(self._live_session.run()), daemon=True)
        self._live_thread.start()

    def _on_mic_pcm(self, pcm: bytes) -> None:
        if not self.agent.paused and self._live_session and self._live_session.connected:
            self._live_session.enqueue_audio(pcm)

    def _on_interrupted(self) -> None:
        if self._audio:
            self._audio.flush_output()
        self.on_debug("[Barge-in] Playback flushed on learner interruption.")

    def _capture_loop(self) -> None:
        interval = 1.0 / max(0.2, self.settings.capture_fps)
        while self._capturing:
            started = time.monotonic()
            live_ready = bool(self._live_session and self._live_session.connected)
            local_ready = self._local_vlm is not None
            # Don't capture/burn frame cap when no vision backend is actually consuming frames.
            if not self.agent.paused and self.authorized_window is not None and (live_ready or local_ready):
                img = capture_window(self.authorized_window.hwnd)
                if img is None:
                    self.on_debug("[Capture] Authorized window minimized or closed; waiting...")
                else:
                    force = self._force_next_frame
                    self._force_next_frame = False
                    event = self.detector.process(img, force=force, reason="requested" if force else "visual_change")
                    if event is not None:
                        if live_ready and self._live_session is not None:
                            self._live_session.enqueue_frame(event.jpeg_bytes)
                        elif local_ready and self._local_vlm is not None:
                            result = self._local_vlm.analyze_frame(event.jpeg_bytes, self.agent.get_lesson_state(), zone=event.zone)
                            if result is not None:
                                res = self.agent.evaluate_observation(result.observed_action, result.confidence)
                                self.on_chat("sutra", res["guidance"], False)
                                self._emit_state()
                        self.on_debug(
                            f"[Frame #{event.frame_index} • {event.zone}] {event.width}x{event.height}, "
                            f"{len(event.jpeg_bytes) // 1024} KB, diff={event.diff_score:.3f}, "
                            f"skipped={self.detector.frames_skipped}"
                        )
            elapsed = time.monotonic() - started
            time.sleep(max(0.05, interval - elapsed))

    def send_user_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        self.on_chat("you", cleaned, False)
        if self._live_session and self._live_session.connected:
            self._force_next_frame = True
            self._live_session.enqueue_text(cleaned)
        elif self.agent.looks_like_question(cleaned):
            # Never grade a learner's question as a completed Photoshop action.
            self.on_chat("sutra", self.agent.answer_question_offline(cleaned), False)
        else:
            res = self.agent.evaluate_observation(cleaned, confidence=0.90)
            self.on_chat("sutra", res["guidance"], False)
            self._emit_state()

    def simulate_action(self, observed_action: str, confidence: float = 0.92) -> dict:
        """Exercise the real SPEC-001 agent + SQLite + highlight loop without spending API credits."""
        res = self.agent.evaluate_observation(observed_action, confidence=confidence)
        self.on_debug(f"[Simulated] {observed_action} @ {confidence:.2f} -> {res['outcome'].upper()}")
        self.on_chat("sutra", res["guidance"], False)
        self._emit_state()
        return res

    def toggle_pause(self) -> None:
        self.agent.pause_tutor(not self.agent.paused, "user_button")

    def stop_session(self) -> None:
        self._capturing = False
        if self._live_session:
            self._live_session.stop()
            self._live_session = None
        self._local_vlm = None
        if self._audio:
            self._audio.stop()
            self._audio = None
        if self.agent.active_session_id:
            self.db.update_session(self.agent.active_session_id, status="stopped", ended=True)
        self.mode = "offline_demo"
        self._set_voice_state("idle")
        self.on_mic_level(0.0)
        self.on_debug("[Session] Stopped. No raw frames saved.")
        self._emit_state()

    def reset_learner_data(self) -> None:
        self.db.clear_learner_data(self.agent.learner_id)
        self.agent.start_lesson("ps_portrait_001")
        self.on_debug("[Privacy] Deleted all local learner observations, mistakes, mastery, and sessions.")
        self._emit_state()

    def snapshot(self) -> dict:
        return {
            "lesson": self.agent.get_lesson_state(),
            "learner": self.agent.get_learner_state(),
            "capturing": self._capturing,
            "mode": self.mode,
            "voice_state": self.voice_state,
            "muted": self.muted,
            "push_to_talk": self.push_to_talk,
            "echo_guard": self.echo_guard,
            "frames_sent": self.detector.frames_sent,
            "frames_skipped": self.detector.frames_skipped,
            "has_live_key": self.settings.has_live_key,
            "authorized_window": self.authorized_window.title if self.authorized_window else None,
        }

    def _emit_state(self) -> None:
        self.on_state(self.snapshot())

    def shutdown(self) -> None:
        self.stop_session()
        self.db.close()
