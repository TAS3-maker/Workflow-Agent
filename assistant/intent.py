from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import requests


@dataclass
class Intent:
    action: str
    query: str = ""
    app: str = ""
    workflow: str = ""
    parameters: dict[str, Any] | None = None


SYSTEM_PROMPT = """You are an intent classifier for a Windows voice assistant. Return exactly one JSON object with keys action, query, app, workflow, parameters. Allowed actions: weather, search, open_app, close_app, computer, workflow, help, unknown. Never claim an action has been performed. Never return code, shell commands, URLs, file paths, or extra keys. Use recent conversation only to understand references in the latest request, and classify only that latest request. For weather put the requested city in query, or leave it empty; use prior turns to resolve phrases like 'there' or 'what about that city'. For search put the user's research question in query. For open_app and close_app use only a simple app name in app (examples: notepad, calculator, camera). Use computer for a request to interact with a desktop app, such as clicking, typing, selecting, scrolling, or pressing a key; put the user's complete task in query and use recent turns to resolve references. Choose computer when the user explicitly refers to a visible or previously opened app, even for a sensitive action; the desktop controller will ask for confirmation before risky controls. Use workflow for a request to run a configured n8n workflow or an integration without a specific desktop app. Do not invent missing recipient details; preserve only what the user said. For help or unclear requests use help or unknown."""


class IntentError(RuntimeError):
    pass


class OllamaIntentParser:
    def __init__(self, base_url: str, model: str) -> None:
        self.url = base_url.rstrip("/") + "/api/chat"
        self.model = model
        self.history: list[dict[str, str]] = []

    def parse(self, text: str) -> Intent:
        response = requests.post(
            self.url,
            json={
                "model": self.model,
                "stream": False,
                "think": False,
                "format": "json",
                "options": {"temperature": 0},
                "messages": ([{"role": "system", "content": SYSTEM_PROMPT}]
                             + self.history[-16:]
                             + [{"role": "user", "content": text[:1500]}]),
            },
            timeout=45,
        )
        response.raise_for_status()
        try:
            raw = json.loads(response.json()["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise IntentError("The local model returned an invalid action. Please try again.") from exc
        action = str(raw.get("action", "unknown")).lower()
        if action not in {"weather", "search", "open_app", "close_app", "computer", "workflow", "help", "unknown"}:
            action = "unknown"
        parameters = raw.get("parameters", {})
        if not isinstance(parameters, dict):
            parameters = {}
        return Intent(
            action=action,
            query=str(raw.get("query", ""))[:1500],
            app=str(raw.get("app", ""))[:80].lower(),
            workflow=str(raw.get("workflow", ""))[:80],
            parameters=parameters,
        )

    def remember(self, user_text: str, assistant_text: str) -> None:
        """Keep recent voice turns so interrupted follow-ups retain their context."""
        self.history.extend([
            {"role": "user", "content": user_text[:1500]},
            {"role": "assistant", "content": assistant_text[:1500]},
        ])
        self.history = self.history[-16:]
