"""Offline local Vision-Language adapter (Ollama Qwen2.5-VL 3B on 127.0.0.1:11434, zero cloud)."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any, Optional

import httpx


@dataclass
class LocalVisionResult:
    observed_action: str
    confidence: float
    explanation: str


class OllamaLocalVision:
    """Queries a local Ollama VLM (recommended: qwen2.5vl:3b) with zero internet dependency."""

    def __init__(self, base_url: str = "http://127.0.0.1:11434", model: str = "qwen2.5vl:3b", timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def is_available(self) -> bool:
        """Fast loopback check to see if Ollama is running and has the requested model."""
        try:
            with httpx.Client(timeout=1.5, trust_env=False) as client:
                res = client.get(f"{self.base_url}/api/tags")
                if res.status_code != 200:
                    return False
                models = [m.get("name", "") for m in res.json().get("models", [])]
                return any(m == self.model or m.startswith(self.model.split(":")[0]) for m in models)
        except Exception:
            return False

    @staticmethod
    def parse_response(raw_text: str) -> Optional[LocalVisionResult]:
        """Extract structured JSON from VLM output safely (handles optional markdown fences)."""
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`").removeprefix("json").strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(cleaned[start : end + 1])
            action = str(data.get("observed_action", "")).strip()
            conf = float(data.get("confidence", 0.0))
            explanation = str(data.get("explanation", "")).strip()
            if not action:
                return None
            return LocalVisionResult(
                observed_action=action,
                confidence=max(0.0, min(1.0, conf)),
                explanation=explanation,
            )
        except Exception:
            return None

    def analyze_frame(self, jpeg_bytes: bytes, lesson_state: dict[str, Any], zone: str = "canvas") -> Optional[LocalVisionResult]:
        step = lesson_state.get("current_step") or {}
        prompt = (
            "You are inspecting a local Adobe Photoshop screenshot for an offline tutoring step.\n"
            f"Changed UI zone: {zone}\n"
            f"Expected action: {step.get('expected_action', '')}\n"
            f"Success signal: {step.get('success_signal', '')}\n"
            "Respond ONLY with JSON: "
            '{"observed_action": "<short tool/action name>", "confidence": <0.0-1.0>, "explanation": "<1 short sentence>"}'
        )
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{
                "role": "user",
                "content": prompt,
                "images": [base64.b64encode(jpeg_bytes).decode("ascii")],
            }],
        }
        try:
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                res = client.post(f"{self.base_url}/api/chat", json=payload)
                res.raise_for_status()
                content = res.json().get("message", {}).get("content", "")
                return self.parse_response(content)
        except Exception:
            return None
