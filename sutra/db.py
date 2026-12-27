"""Exact SPEC-001 SQLite schema for learner state, lessons, observations, mistakes, and sessions."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS learners (
    id TEXT PRIMARY KEY,
    preferred_language TEXT NOT NULL DEFAULT 'en',
    skill_level TEXT NOT NULL DEFAULT 'beginner',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    application TEXT NOT NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS lesson_steps (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    step_order INTEGER NOT NULL,
    skill_id TEXT NOT NULL,
    instruction TEXT NOT NULL,
    expected_action TEXT NOT NULL,
    evaluation_rules TEXT NOT NULL,
    FOREIGN KEY (lesson_id) REFERENCES lessons(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS learner_skill (
    learner_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    mastery REAL NOT NULL DEFAULT 0.0,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT,
    PRIMARY KEY (learner_id, skill_id),
    FOREIGN KEY (learner_id) REFERENCES learners(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS observations (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    lesson_id TEXT NOT NULL,
    step_id TEXT,
    observation_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    confidence REAL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (learner_id) REFERENCES learners(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS mistakes (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    lesson_id TEXT NOT NULL,
    step_id TEXT,
    expected_action TEXT NOT NULL,
    observed_action TEXT NOT NULL,
    confidence REAL NOT NULL,
    resolution TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (learner_id) REFERENCES learners(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    lesson_id TEXT NOT NULL,
    current_step_id TEXT,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    FOREIGN KEY (learner_id) REFERENCES learners(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_observations_session ON observations(learner_id, lesson_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mistakes_learner ON mistakes(learner_id, lesson_id, created_at DESC);
"""


class TutorDatabase:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ensure_learner(self, learner_id: str = "default", preferred_language: str = "en", skill_level: str = "beginner") -> dict[str, Any]:
        now = utc_now()
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM learners WHERE id = ?", (learner_id,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO learners (id, preferred_language, skill_level, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (learner_id, preferred_language, skill_level, now, now),
                )
                row = conn.execute("SELECT * FROM learners WHERE id = ?", (learner_id,)).fetchone()
        return dict(row)

    def update_learner(self, learner_id: str, preferred_language: str | None = None, skill_level: str | None = None) -> dict[str, Any]:
        self.ensure_learner(learner_id)
        with self.tx() as conn:
            if preferred_language is not None:
                conn.execute("UPDATE learners SET preferred_language = ?, updated_at = ? WHERE id = ?", (preferred_language, utc_now(), learner_id))
            if skill_level is not None:
                conn.execute("UPDATE learners SET skill_level = ?, updated_at = ? WHERE id = ?", (skill_level, utc_now(), learner_id))
            row = conn.execute("SELECT * FROM learners WHERE id = ?", (learner_id,)).fetchone()
        return dict(row)

    def upsert_lesson(self, lesson: dict[str, Any]) -> None:
        title = lesson["title"]["en"] if isinstance(lesson["title"], dict) else lesson["title"]
        goal = lesson["goal"]["en"] if isinstance(lesson["goal"], dict) else lesson["goal"]
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO lessons (id, application, title, goal, version)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    application=excluded.application, title=excluded.title,
                    goal=excluded.goal, version=excluded.version
                """,
                (lesson["lesson_id"], lesson["application"], title, goal, int(lesson.get("version", 1))),
            )
            for step in lesson["steps"]:
                instruction = step["instruction"]["en"] if isinstance(step["instruction"], dict) else step["instruction"]
                conn.execute(
                    """
                    INSERT INTO lesson_steps (id, lesson_id, step_order, skill_id, instruction, expected_action, evaluation_rules)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        step_order=excluded.step_order, skill_id=excluded.skill_id,
                        instruction=excluded.instruction, expected_action=excluded.expected_action,
                        evaluation_rules=excluded.evaluation_rules
                    """,
                    (
                        step["id"],
                        lesson["lesson_id"],
                        int(step["step_order"]),
                        step["skill_id"],
                        instruction,
                        step["expected_action"],
                        json.dumps(step.get("evaluation_rules", {}), ensure_ascii=False),
                    ),
                )

    def start_session(self, learner_id: str, lesson_id: str, first_step_id: str | None) -> dict[str, Any]:
        sid = f"sess_{uuid.uuid4().hex[:12]}"
        now = utc_now()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO sessions (id, learner_id, lesson_id, current_step_id, status, started_at) VALUES (?, ?, ?, ?, 'active', ?)",
                (sid, learner_id, lesson_id, first_step_id, now),
            )
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def update_session(self, session_id: str, current_step_id: str | None = None, status: str | None = None, ended: bool = False) -> dict[str, Any]:
        with self.tx() as conn:
            if current_step_id is not None:
                conn.execute("UPDATE sessions SET current_step_id = ? WHERE id = ?", (current_step_id, session_id))
            if status is not None:
                conn.execute("UPDATE sessions SET status = ? WHERE id = ?", (status, session_id))
            if ended:
                conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (utc_now(), session_id))
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row)

    def get_skills(self, learner_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM learner_skill WHERE learner_id = ? ORDER BY skill_id", (learner_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def update_skill_mastery(self, learner_id: str, skill_id: str, delta: float) -> dict[str, Any]:
        now = utc_now()
        with self.tx() as conn:
            row = conn.execute(
                "SELECT mastery, attempts FROM learner_skill WHERE learner_id = ? AND skill_id = ?",
                (learner_id, skill_id),
            ).fetchone()
            if row is None:
                mastery = max(0.0, min(1.0, delta))
                attempts = 1
                conn.execute(
                    "INSERT INTO learner_skill (learner_id, skill_id, mastery, attempts, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                    (learner_id, skill_id, mastery, attempts, now),
                )
            else:
                mastery = max(0.0, min(1.0, float(row["mastery"]) + delta))
                attempts = int(row["attempts"]) + 1
                conn.execute(
                    "UPDATE learner_skill SET mastery = ?, attempts = ?, last_seen_at = ? WHERE learner_id = ? AND skill_id = ?",
                    (mastery, attempts, now, learner_id, skill_id),
                )
            out = conn.execute(
                "SELECT * FROM learner_skill WHERE learner_id = ? AND skill_id = ?",
                (learner_id, skill_id),
            ).fetchone()
        return dict(out)

    def record_observation(
        self,
        learner_id: str,
        lesson_id: str,
        step_id: str | None,
        observation_type: str,
        payload: dict[str, Any],
        confidence: float | None = None,
    ) -> dict[str, Any]:
        oid = f"obs_{uuid.uuid4().hex[:12]}"
        now = utc_now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO observations (id, learner_id, lesson_id, step_id, observation_type, payload_json, confidence, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (oid, learner_id, lesson_id, step_id, observation_type, json.dumps(payload, ensure_ascii=False), confidence, now),
            )
            row = conn.execute("SELECT * FROM observations WHERE id = ?", (oid,)).fetchone()
        return dict(row)

    def record_mistake(
        self,
        learner_id: str,
        lesson_id: str,
        step_id: str | None,
        expected_action: str,
        observed_action: str,
        confidence: float,
        resolution: str | None = None,
    ) -> dict[str, Any]:
        mid = f"msk_{uuid.uuid4().hex[:12]}"
        now = utc_now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO mistakes (id, learner_id, lesson_id, step_id, expected_action, observed_action, confidence, resolution, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, learner_id, lesson_id, step_id, expected_action, observed_action, float(confidence), resolution, now),
            )
            row = conn.execute("SELECT * FROM mistakes WHERE id = ?", (mid,)).fetchone()
        return dict(row)

    def list_mistakes(self, learner_id: str, lesson_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            if lesson_id:
                rows = self._conn.execute(
                    "SELECT * FROM mistakes WHERE learner_id = ? AND lesson_id = ? ORDER BY created_at DESC LIMIT ?",
                    (learner_id, lesson_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM mistakes WHERE learner_id = ? ORDER BY created_at DESC LIMIT ?",
                    (learner_id, limit),
                ).fetchall()
        return [dict(r) for r in rows]

    def resolve_latest_mistake(self, learner_id: str, lesson_id: str, step_id: str, resolution: str) -> None:
        with self.tx() as conn:
            row = conn.execute(
                """
                SELECT id FROM mistakes
                WHERE learner_id = ? AND lesson_id = ? AND step_id = ? AND (resolution IS NULL OR resolution = '')
                ORDER BY created_at DESC LIMIT 1
                """,
                (learner_id, lesson_id, step_id),
            ).fetchone()
            if row:
                conn.execute("UPDATE mistakes SET resolution = ? WHERE id = ?", (resolution, row["id"]))

    def clear_learner_data(self, learner_id: str = "default") -> None:
        """Privacy control: remove all recorded observations, mistakes, mastery, and sessions."""
        with self.tx() as conn:
            for table in ("observations", "mistakes", "learner_skill", "sessions"):
                conn.execute(f"DELETE FROM {table} WHERE learner_id = ?", (learner_id,))
