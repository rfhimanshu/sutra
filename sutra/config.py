"""Centralized Windows-only settings for Sutra Live Computer Tutor."""
from pathlib import Path
import os
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LESSONS_DIR = PROJECT_ROOT / "lessons"


def default_db_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) / "Sutra" if local_app_data else PROJECT_ROOT / ".data"
    base.mkdir(parents=True, exist_ok=True)
    return base / "sutra.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    gemini_api_key: SecretStr = SecretStr("")
    gemini_live_model: str = "gemini-4-live"
    gemini_voice_name: str = "Aoede"
    default_language: str = Field(default="en", pattern="^(en|hi)$")

    target_app_filter: str = "Photoshop"
    capture_fps: float = Field(default=1.0, gt=0.1, le=5.0)
    max_frame_edge: int = Field(default=1024, ge=320, le=1920)
    jpeg_quality: int = Field(default=72, ge=30, le=95)
    change_threshold: float = Field(default=0.035, gt=0.001, lt=0.5)
    change_cooldown_seconds: float = Field(default=2.0, ge=0.2, le=30.0)
    max_frames_per_session: int = Field(default=180, ge=10, le=2000)

    confidence_threshold: float = Field(default=0.70, ge=0.3, le=0.99)
    save_debug_frames: bool = False
    db_path: Path = Field(default_factory=default_db_path)

    @property
    def has_live_key(self) -> bool:
        return bool(self.gemini_api_key.get_secret_value().strip())
