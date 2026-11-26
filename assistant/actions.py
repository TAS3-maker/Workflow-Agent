from __future__ import annotations

import os
import subprocess
from typing import Any

import requests
from ddgs import DDGS

from assistant.config import Settings
from assistant.intent import Intent


class ActionHandler:
    # Only close these supported Windows apps, and request a normal window
    # close rather than force-terminating their processes.
    CLOSE_PROCESS_NAMES = {
        "notepad": ("notepad",),
        "calculator": ("CalculatorApp", "Calculator"),
        "camera": ("WindowsCamera", "WindowsCameraApp"),
    }

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def execute(self, intent: Intent) -> tuple[str, bool]:
        """Return (spoken result, whether the request needs confirmation)."""
        if intent.action == "weather":
            return self.weather(intent.query), False
        if intent.action == "search":
            return self.search(intent.query), False
        if intent.action == "open_app":
            return self.open_app(intent.app), False
        if intent.action == "close_app":
            return self.close_app(intent.app), False
        if intent.action == "workflow":
            if self.is_risky_workflow(intent):
                # Do not touch the external webhook until the user confirms by voice.
                return "This workflow needs your confirmation before it is sent.", True
            return self.workflow(intent), False
        if intent.action == "help":
            return ("You can ask for weather, web research, or to open or close a supported app. "
                    "You can also run a configured n8n workflow."), False
        return "I couldn't identify that request. Try asking for weather, research, or an allowed app.", False

    def weather(self, place: str) -> str:
        location = place.strip() or f"{self.settings.city}, {self.settings.country}"
        try:
            geo = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": location.split(",")[0], "count": 1, "language": "en", "format": "json"},
                timeout=10,
            ).json().get("results", [])
            if not geo:
                return f"I couldn't find {location}. Try naming the city again."
            item = geo[0]
            forecast = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params={"latitude": item["latitude"], "longitude": item["longitude"],
                        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                        "timezone": "auto"},
                timeout=10,
            ).json()["current"]
            description = self._weather_description(forecast.get("weather_code", -1))
            return (f"Current weather in {item['name']}: {description}, "
                    f"{forecast['temperature_2m']} degrees Celsius, feels like "
                    f"{forecast['apparent_temperature']} degrees, wind "
                    f"{forecast['wind_speed_10m']} kilometres per hour.")
        except (requests.RequestException, KeyError, ValueError, IndexError):
            return "I couldn't retrieve the weather right now. Check your internet connection and try again."

    @staticmethod
    def _weather_description(code: int) -> str:
        if code == 0: return "clear skies"
        if code in (1, 2, 3): return "partly cloudy"
        if code in (45, 48): return "foggy"
        if code in (51, 53, 55, 56, 57): return "drizzle"
        if code in (61, 63, 65, 66, 67, 80, 81, 82): return "rain"
        if code in (71, 73, 75, 77, 85, 86): return "snow"
        if code in (95, 96, 99): return "thunderstorms"
        return "current conditions"

    @staticmethod
    def search(query: str) -> str:
        if not query.strip():
            return "What would you like me to research?"
        try:
            results = list(DDGS().text(query, max_results=4))
            if not results:
                return "I didn't find useful search results. Try rephrasing the question."
            lines = [f"{r.get('title', 'Result')}: {r.get('body', '')}" for r in results[:3]]
            return "Here is a short web research summary from search snippets. " + " ".join(lines)
        except Exception:
            return "Web search is unavailable. Check the connection and try again."

    def open_app(self, name: str) -> str:
        command = self.settings.allowed_apps.get(name.strip().lower())
        if not command:
            choices = ", ".join(sorted(self.settings.allowed_apps))
            return f"That app isn't allowed yet. Configured apps are: {choices}. Add trusted apps in the ALLOWED_APPS setting."
        try:
            if command.lower().endswith(":"):
                os.startfile(command)  # Windows URI activation, e.g. Camera.
            else:
                subprocess.Popen(command, shell=False, close_fds=True)
            return f"Opening {name}."
        except (OSError, subprocess.SubprocessError):
            return f"I couldn't open {name}. Check its configured command."

    def close_app(self, name: str) -> str:
        alias = name.strip().lower()
        if alias not in self.settings.allowed_apps:
            choices = ", ".join(sorted(self.settings.allowed_apps))
            return f"That app isn't allowed yet. Configured apps are: {choices}."
        process_names = self.CLOSE_PROCESS_NAMES.get(alias)
        if not process_names:
            return f"Closing {name} isn't configured yet."

        # Packaged Windows apps can run behind ApplicationFrameHost, so their
        # process may not expose a closable main-window handle. Try the actual
        # app window title through UI Automation first.
        try:
            from pywinauto import Desktop
            title_tokens = {"notepad": ("notepad",), "calculator": ("calculator",),
                            "camera": ("camera",)}[alias]
            for window in Desktop(backend="uia").windows():
                title = str(window.window_text() or "").strip().lower()
                if any(title == token or title.startswith(token + " -") or title.endswith(" - " + token)
                       for token in title_tokens):
                    window.close()
                    return f"Closing {name}."
        except Exception:
            pass

        # The process names come from this fixed map, never from model output.
        names_literal = ",".join(f"'{process_name}'" for process_name in process_names)
        script = (
            f"$names = @({names_literal}); $closed = $false; "
            "foreach ($name in $names) { "
            "$processes = Get-Process -Name $name -ErrorAction SilentlyContinue; "
            "foreach ($process in $processes) { "
            "if ($process.MainWindowHandle -ne 0 -and $process.CloseMainWindow()) { $closed = $true } "
            "} }; if ($closed) { exit 0 } else { exit 2 }"
        )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                return f"Closing {name}."
            return f"I couldn't find an open {name} window to close."
        except (OSError, subprocess.SubprocessError):
            return f"I couldn't close {name}. Check that the Windows app is open."

    @staticmethod
    def is_risky_workflow(intent: Intent) -> bool:
        text = (intent.workflow + " " + intent.query + " " + str(intent.parameters or {})).lower()
        risky = ("send", "message", "email", "text", "call", "delete", "remove", "erase", "payment")
        return any(word in text for word in risky)

    def workflow(self, intent: Intent) -> str:
        if not self.settings.n8n_webhook_url:
            return ("n8n is not connected yet. Set N8N_WEBHOOK_URL in the .env file "
                    "after you create and activate your webhook workflow.")
        try:
            response = requests.post(
                self.settings.n8n_webhook_url,
                json={"workflow": intent.workflow, "query": intent.query,
                      "parameters": intent.parameters or {}},
                timeout=20,
            )
            response.raise_for_status()
            return "The configured n8n workflow accepted the request."
        except requests.RequestException:
            return "I couldn't reach n8n. Check that it is running and the webhook URL is correct."
