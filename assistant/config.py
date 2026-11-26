from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    assistant_name: str
    ollama_url: str
    ollama_model: str
    vision_model: str
    wake_word: str
    whisper_model: str
    n8n_webhook_url: str
    city: str
    country: str
    wake_threshold: float
    speech_timeout_seconds: int
    silence_seconds: float
    followup_timeout_seconds: int
    allowed_apps: dict[str, str]

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        defaults = {
            "notepad": "notepad.exe",
            "calculator": "calc.exe",
            "camera": "microsoft.windows.camera:",
        }
        custom_apps = {
            key.strip().lower(): value.strip()
            for item in os.getenv("ALLOWED_APPS", "").split(";")
            if "=" in item
            for key, value in [item.split("=", 1)]
            if key.strip() and value.strip()
        }
        defaults.update(custom_apps)
        threshold = float(os.getenv("WAKE_THRESHOLD", "0.55"))
        return cls(
            assistant_name=os.getenv("ASSISTANT_NAME", "Tusk").strip() or "Tusk",
            ollama_url=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"),
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct"),
            vision_model=os.getenv("VISION_MODEL", "qwen3-vl:2b"),
            wake_word=os.getenv("WAKE_WORD", "hey_jarvis"),
            whisper_model=os.getenv("WHISPER_MODEL", "base"),
            n8n_webhook_url=os.getenv("N8N_WEBHOOK_URL", ""),
            city=os.getenv("WEATHER_CITY", "Gurugram"),
            country=os.getenv("WEATHER_COUNTRY", "India"),
            wake_threshold=min(max(threshold, 0.05), 0.99),
            speech_timeout_seconds=max(3, int(os.getenv("SPEECH_TIMEOUT_SECONDS", "12"))),
            silence_seconds=max(0.4, float(os.getenv("SILENCE_SECONDS", "1.2"))),
            followup_timeout_seconds=min(max(int(os.getenv("FOLLOWUP_TIMEOUT_SECONDS", "15")), 0), 20),
            allowed_apps=defaults,
        )

    @property
    def data_dir(self) -> Path:
        return Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "VoiceWorkflowAssistant"
