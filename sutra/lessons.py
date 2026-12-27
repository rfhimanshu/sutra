"""Lesson graph loader for Sutra desktop software tutoring."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sutra.config import LESSONS_DIR


def load_lesson(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("lesson_id", "application", "title", "goal", "steps"):
        if key not in data:
            raise ValueError(f"Lesson {path.name} missing required key: {key}")
    if not data["steps"]:
        raise ValueError(f"Lesson {path.name} has no steps")
    data["steps"] = sorted(data["steps"], key=lambda s: int(s["step_order"]))
    return data


def load_all_lessons(directory: Path = LESSONS_DIR) -> dict[str, dict[str, Any]]:
    lessons: dict[str, dict[str, Any]] = {}
    if not directory.exists():
        return lessons
    for file in sorted(directory.glob("*.json")):
        lesson = load_lesson(file)
        lessons[lesson["lesson_id"]] = lesson
    return lessons


def localized_text(value: Any, language: str = "en") -> str:
    if isinstance(value, dict):
        return str(value.get(language) or value.get("en") or next(iter(value.values()), ""))
    return str(value)
