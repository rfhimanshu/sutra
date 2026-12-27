"""Educational Agent layer implementing SPEC-001's 12 tools and adaptive loop."""
from __future__ import annotations

from typing import Any, Callable

from sutra.db import TutorDatabase
from sutra.lessons import localized_text


# Exact tool names specified by SPEC-001
SPEC_TOOL_NAMES = (
    "get_lesson_state",
    "get_learner_state",
    "record_observation",
    "record_mistake",
    "update_mastery",
    "mark_step_complete",
    "request_observation",
    "change_difficulty",
    "highlight_region",
    "repeat_instruction",
    "advance_lesson",
    "pause_tutor",
)


class EducationalAgent:
    """Owns lesson/learner state transitions, confidence-aware evaluation, and tool execution."""

    def __init__(
        self,
        db: TutorDatabase,
        lessons: dict[str, dict[str, Any]],
        learner_id: str = "default",
        confidence_threshold: float = 0.70,
        on_highlight: Callable[[float, float, float, float, str], None] | None = None,
        on_pause: Callable[[bool, str], None] | None = None,
        on_request_observation: Callable[[str], None] | None = None,
    ):
        self.db = db
        self.lessons = lessons
        self.learner_id = learner_id
        self.confidence_threshold = confidence_threshold
        self.on_highlight = on_highlight
        self.on_pause = on_pause
        self.on_request_observation = on_request_observation

        self.db.ensure_learner(learner_id)
        for lesson in self.lessons.values():
            self.db.upsert_lesson(lesson)

        self.active_lesson_id: str | None = None
        self.active_session_id: str | None = None
        self.current_step_index: int = 0
        self.difficulty: str = "beginner"
        self.paused: bool = False
        self.last_guidance: str = ""

    @property
    def language(self) -> str:
        return self.db.ensure_learner(self.learner_id)["preferred_language"]

    def set_language(self, lang: str) -> None:
        if lang not in ("en", "hi"):
            raise ValueError(f"Unsupported language: {lang}")
        self.db.update_learner(self.learner_id, preferred_language=lang)

    def start_lesson(self, lesson_id: str) -> dict[str, Any]:
        if lesson_id not in self.lessons:
            raise KeyError(f"Unknown lesson: {lesson_id}")
        lesson = self.lessons[lesson_id]
        self.active_lesson_id = lesson_id
        self.current_step_index = 0
        self.paused = False
        first_step = lesson["steps"][0]
        session = self.db.start_session(self.learner_id, lesson_id, first_step["id"])
        self.active_session_id = session["id"]
        self.last_guidance = localized_text(first_step["instruction"], self.language)
        return self.get_lesson_state()

    def _active_lesson(self) -> dict[str, Any]:
        if not self.active_lesson_id:
            if not self.lessons:
                raise RuntimeError("No lessons loaded")
            self.start_lesson(next(iter(self.lessons)))
        return self.lessons[self.active_lesson_id]  # type: ignore[index]

    def _current_step(self) -> dict[str, Any] | None:
        lesson = self._active_lesson()
        if 0 <= self.current_step_index < len(lesson["steps"]):
            return lesson["steps"][self.current_step_index]
        return None

    # --- SPEC-001 Agent Tools ---

    def get_lesson_state(self) -> dict[str, Any]:
        lesson = self._active_lesson()
        step = self._current_step()
        lang = self.language
        return {
            "session_id": self.active_session_id,
            "lesson_id": lesson["lesson_id"],
            "application": lesson["application"],
            "title": localized_text(lesson["title"], lang),
            "goal": localized_text(lesson["goal"], lang),
            "step_index": self.current_step_index,
            "total_steps": len(lesson["steps"]),
            "completed": step is None,
            "paused": self.paused,
            "difficulty": self.difficulty,
            "current_step": None if step is None else {
                "id": step["id"],
                "skill_id": step["skill_id"],
                "instruction": localized_text(step["instruction"], lang),
                "expected_action": step["expected_action"],
                "success_signal": step["success_signal"],
            },
        }

    def get_learner_state(self) -> dict[str, Any]:
        learner = self.db.ensure_learner(self.learner_id)
        skills = self.db.get_skills(self.learner_id)
        mistakes = self.db.list_mistakes(self.learner_id, self.active_lesson_id, limit=10)
        return {
            "learner_id": learner["id"],
            "preferred_language": learner["preferred_language"],
            "skill_level": learner["skill_level"],
            "difficulty": self.difficulty,
            "skills": skills,
            "recent_mistakes": mistakes,
        }

    def record_observation(self, observation_type: str, summary: str, confidence: float = 0.9, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        lesson = self._active_lesson()
        step = self._current_step()
        payload = {"summary": summary, **(extra or {})}
        return self.db.record_observation(
            self.learner_id,
            lesson["lesson_id"],
            step["id"] if step else None,
            observation_type,
            payload,
            confidence=confidence,
        )

    def record_mistake(self, expected_action: str, observed_action: str, confidence: float, resolution: str | None = None) -> dict[str, Any]:
        lesson = self._active_lesson()
        step = self._current_step()
        return self.db.record_mistake(
            self.learner_id,
            lesson["lesson_id"],
            step["id"] if step else None,
            expected_action,
            observed_action,
            confidence,
            resolution=resolution,
        )

    def update_mastery(self, skill_id: str, delta: float) -> dict[str, Any]:
        return self.db.update_skill_mastery(self.learner_id, skill_id, delta)

    def mark_step_complete(self, step_id: str | None = None) -> dict[str, Any]:
        lesson = self._active_lesson()
        step = self._current_step()
        if step is None:
            return {"status": "already_completed", "lesson_id": lesson["lesson_id"]}
        if step_id and step_id != step["id"]:
            return {"status": "step_mismatch", "expected_step_id": step["id"]}
        self.db.resolve_latest_mistake(self.learner_id, lesson["lesson_id"], step["id"], "corrected_on_retry")
        updated = self.update_mastery(step["skill_id"], 0.35)
        self.current_step_index += 1
        next_step = self._current_step()
        if self.active_session_id:
            if next_step is not None:
                self.db.update_session(self.active_session_id, current_step_id=next_step["id"])
                self.last_guidance = localized_text(next_step["instruction"], self.language)
            else:
                self.db.update_session(self.active_session_id, status="completed", ended=True)
                self.last_guidance = (
                    "बहुत बढ़िया! आपने यह पूरा पोर्ट्रेट रीटचिंग पाठ पूरा कर लिया।"
                    if self.language == "hi"
                    else "Great work! You completed the portrait blemish removal lesson."
                )
        return {"status": "completed", "mastery": updated, "next_step": None if next_step is None else next_step["id"]}

    def request_observation(self, reason: str = "verify_action") -> dict[str, Any]:
        if self.on_request_observation:
            self.on_request_observation(reason)
        return {"status": "observation_requested", "reason": reason}

    def change_difficulty(self, level: str) -> dict[str, Any]:
        if level not in ("beginner", "intermediate", "advanced"):
            return {"status": "error", "message": f"Invalid level: {level}"}
        self.difficulty = level
        self.db.update_learner(self.learner_id, skill_level=level)
        return {"status": "updated", "difficulty": level}

    def highlight_region(self, x: float, y: float, w: float, h: float, label: str = "") -> dict[str, Any]:
        x = max(0.0, min(1.0, float(x)))
        y = max(0.0, min(1.0, float(y)))
        w = max(0.01, min(1.0 - x, float(w)))
        h = max(0.01, min(1.0 - y, float(h)))
        if self.on_highlight:
            self.on_highlight(x, y, w, h, label)
        return {"status": "highlighted", "x": x, "y": y, "w": w, "h": h, "label": label}

    def repeat_instruction(self) -> dict[str, Any]:
        step = self._current_step()
        if step is None:
            return {"instruction": self.last_guidance}
        msg = localized_text(step["instruction"], self.language)
        self.last_guidance = msg
        return {"step_id": step["id"], "instruction": msg}

    def advance_lesson(self) -> dict[str, Any]:
        ids = list(self.lessons.keys())
        if not ids:
            return {"status": "no_lessons"}
        if self.active_lesson_id not in ids:
            return self.start_lesson(ids[0])
        nxt = ids[(ids.index(self.active_lesson_id) + 1) % len(ids)]
        return self.start_lesson(nxt)

    def pause_tutor(self, paused: bool = True, reason: str = "user_requested") -> dict[str, Any]:
        self.paused = bool(paused)
        if self.active_session_id:
            self.db.update_session(self.active_session_id, status="paused" if self.paused else "active")
        if self.on_pause:
            self.on_pause(self.paused, reason)
        return {"status": "paused" if self.paused else "active", "reason": reason}

    def execute_tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch a tool call from Gemini Live (or local test harness)."""
        params = dict(args or {})
        handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "get_lesson_state": self.get_lesson_state,
            "get_learner_state": self.get_learner_state,
            "record_observation": self.record_observation,
            "record_mistake": self.record_mistake,
            "update_mastery": self.update_mastery,
            "mark_step_complete": self.mark_step_complete,
            "request_observation": self.request_observation,
            "change_difficulty": self.change_difficulty,
            "highlight_region": self.highlight_region,
            "repeat_instruction": self.repeat_instruction,
            "advance_lesson": self.advance_lesson,
            "pause_tutor": self.pause_tutor,
        }
        if name not in handlers:
            return {"status": "error", "message": f"Unknown tool: {name}"}
        return handlers[name](**params)

    # --- Confidence-aware deterministic evaluator (also powers Offline Demo Mode) ---

    def evaluate_observation(self, observed_action: str, confidence: float) -> dict[str, Any]:
        """Evaluate an observed Photoshop action against the active lesson step."""
        step = self._current_step()
        lang = self.language
        if step is None:
            return {"outcome": "lesson_complete", "guidance": self.last_guidance, "confidence": confidence}

        self.record_observation("ui_action", observed_action, confidence=confidence)
        lowered = observed_action.lower()
        rules = step.get("evaluation_rules", {})

        # Confidence-aware policy: never scold confidently when uncertain.
        if confidence < self.confidence_threshold:
            if lang == "hi":
                msg = (
                    f"मुझे लगता है आपने '{observed_action}' चुना हो सकता है, लेकिन मैं पूरी तरह निश्चित नहीं हूँ। "
                    f"क्या आपका मतलब '{step['expected_action']}' था? एक बार फिर दिखाएँ।"
                )
            else:
                msg = (
                    f"I think I may have seen '{observed_action}', but I'm not fully certain. "
                    f"Did you mean to {step['expected_action']}? Let me look again."
                )
            self.last_guidance = msg
            self.request_observation("low_confidence_clarification")
            return {"outcome": "uncertain", "guidance": msg, "confidence": confidence}

        # Check deliberate/known mistakes first (e.g., Clone Stamp instead of Healing Brush)
        for mistake in rules.get("known_mistakes", []):
            if any(kw.lower() in lowered for kw in mistake.get("observed_keywords", [])):
                self.record_mistake(step["expected_action"], observed_action, confidence)
                self.update_mastery(step["skill_id"], -0.10)
                if "highlight" in mistake:
                    h = mistake["highlight"]
                    self.highlight_region(h["x"], h["y"], h["w"], h["h"], h.get("label", ""))
                reason = localized_text(mistake["reason"], lang)
                hint = localized_text(mistake["adapted_hint"], lang)
                msg = f"{reason} {hint}"
                self.last_guidance = msg
                return {"outcome": "mistake", "guidance": msg, "confidence": confidence}

        # Guard against negated phrases like "I did not select Healing Brush" falsely completing the step.
        negation_tokens = (" not ", "n't ", "never ", "no ", "नहीं", "ना ", "nahi ")
        padded = f" {lowered} "
        has_negation = any(tok in padded for tok in negation_tokens)

        # Check success criteria
        if not has_negation and any(kw.lower() in lowered for kw in rules.get("required_keywords", [])):
            res = self.mark_step_complete(step["id"])
            if res.get("next_step") is None:
                msg = self.last_guidance
            elif lang == "hi":
                msg = f"बहुत अच्छे! '{step['expected_action']}' सही था। अगला कदम: {self.last_guidance}"
            else:
                msg = f"Nice! I can see you completed '{step['expected_action']}'. Next: {self.last_guidance}"
            self.last_guidance = msg
            return {"outcome": "correct", "guidance": msg, "confidence": confidence, "mastery": res.get("mastery")}

        # Neutral / unrecognized action — ask for verification
        if lang == "hi":
            msg = f"मैंने '{observed_action}' देखा। इस कदम के लिए लक्ष्य है: {localized_text(step['instruction'], 'hi')}"
        else:
            msg = f"I saw '{observed_action}'. For this step, try: {localized_text(step['instruction'], 'en')}"
        self.last_guidance = msg
        return {"outcome": "needs_retry", "guidance": msg, "confidence": confidence}

    @staticmethod
    def looks_like_question(text: str) -> bool:
        """Distinguish learner questions from observed Photoshop actions so questions never complete steps."""
        t = text.strip().lower()
        if not t:
            return False
        if t.endswith("?"):
            return True
        prefixes = ("what ", "how ", "why ", "where ", "which ", "when ", "can ", "explain ", "help", "kya ", "kaise ", "kyun ", "क्या ", "कैसे ", "क्यों ", "कहाँ ")
        return t.startswith(prefixes)

    def answer_question_offline(self, question: str) -> str:
        """Provide grounded, honest offline help without altering mastery or completing the active step."""
        step = self._current_step()
        lang = self.language
        if step is None:
            return self.last_guidance or ("Lesson complete!" if lang == "en" else "पाठ पूरा हो गया!")
        instruction = localized_text(step["instruction"], lang)
        mistakes = step.get("evaluation_rules", {}).get("known_mistakes", [])
        extra = ""
        if mistakes:
            extra = " " + localized_text(mistakes[0]["reason"], lang)
        if lang == "hi":
            return f"अभी ऑफ़लाइन मोड में हूँ — इस कदम के लिए: {instruction}{extra}"
        return f"I'm in offline mode right now — for this step: {instruction}{extra}"

    def system_prompt(self) -> str:
        state = self.get_lesson_state()
        lang_name = "Hindi (mix natural English Photoshop tool names like Healing Brush / Clone Stamp)" if self.language == "hi" else "English"
        return (
            "You are Sutra, an expert real-time Adobe Photoshop tutor observing the learner's authorized Photoshop window.\n"
            f"Respond in concise, warm spoken {lang_name}.\n"
            "You are NOT the source of truth for learner progress. ALWAYS use the provided tools "
            "(get_lesson_state, get_learner_state, record_observation, record_mistake, update_mastery, "
            "mark_step_complete, highlight_region, request_observation, change_difficulty, repeat_instruction, "
            "advance_lesson, pause_tutor) to track state.\n"
            "Confidence policy: If unsure what tool or action occurred (confidence < 0.70), politely hedge "
            "('I think you may have selected...') and call request_observation instead of giving a wrong correction.\n"
            "When you spot a mistake like Clone Stamp instead of Healing Brush, call record_mistake, "
            "highlight_region on the right toolbar control, explain the difference briefly, and ask them to retry.\n"
            f"Current lesson state: {state}"
        )


def gemini_tool_declarations() -> list[dict[str, Any]]:
    """Function declarations for Gemini Live API LiveConnectConfig."""
    return [{
        "function_declarations": [
            {"name": "get_lesson_state", "description": "Fetch the active lesson, step, and expected action from SQLite."},
            {"name": "get_learner_state", "description": "Fetch learner mastery, language, skill level, and recent mistakes."},
            {
                "name": "record_observation",
                "description": "Record a meaningful observation from the Photoshop window.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "observation_type": {"type": "STRING"},
                        "summary": {"type": "STRING"},
                        "confidence": {"type": "NUMBER"},
                    },
                    "required": ["observation_type", "summary", "confidence"],
                },
            },
            {
                "name": "record_mistake",
                "description": "Record a detected mistake when learner action diverges from expected action.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "expected_action": {"type": "STRING"},
                        "observed_action": {"type": "STRING"},
                        "confidence": {"type": "NUMBER"},
                    },
                    "required": ["expected_action", "observed_action", "confidence"],
                },
            },
            {
                "name": "update_mastery",
                "description": "Adjust learner mastery score for a skill (-1.0 to 1.0 delta).",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"skill_id": {"type": "STRING"}, "delta": {"type": "NUMBER"}},
                    "required": ["skill_id", "delta"],
                },
            },
            {
                "name": "mark_step_complete",
                "description": "Mark the current lesson step complete after observing success.",
                "parameters": {"type": "OBJECT", "properties": {"step_id": {"type": "STRING"}}},
            },
            {
                "name": "request_observation",
                "description": "Request a fresh Photoshop screenshot when uncertain or verifying a retry.",
                "parameters": {"type": "OBJECT", "properties": {"reason": {"type": "STRING"}}},
            },
            {
                "name": "change_difficulty",
                "description": "Change tutoring difficulty level.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"level": {"type": "STRING", "enum": ["beginner", "intermediate", "advanced"]}},
                    "required": ["level"],
                },
            },
            {
                "name": "highlight_region",
                "description": "Draw a visual highlight rectangle over a Photoshop region (normalized 0-1 coordinates).",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "x": {"type": "NUMBER"},
                        "y": {"type": "NUMBER"},
                        "w": {"type": "NUMBER"},
                        "h": {"type": "NUMBER"},
                        "label": {"type": "STRING"},
                    },
                    "required": ["x", "y", "w", "h"],
                },
            },
            {"name": "repeat_instruction", "description": "Repeat the current lesson step instruction."},
            {"name": "advance_lesson", "description": "Move to the next lesson."},
            {
                "name": "pause_tutor",
                "description": "Pause or resume tutoring observation.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"paused": {"type": "BOOLEAN"}, "reason": {"type": "STRING"}},
                },
            },
        ]
    }]
