from __future__ import annotations

import requests

from assistant.actions import ActionHandler
from assistant.config import Settings
from assistant.intent import IntentError, OllamaIntentParser
from assistant.voice import VoiceIO


class Assistant:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.parser = OllamaIntentParser(settings.ollama_url, settings.ollama_model)
        self.actions = ActionHandler(settings)
        self.voice: VoiceIO | None = None
        self.computer_agent = None

    def run(self) -> None:
        print(f"{self.settings.assistant_name} voice assistant")
        print("Press Ctrl+C to stop. First startup may download speech models.")
        try:
            self._check_ollama()
            self.voice = VoiceIO(
                self.settings.wake_word, self.settings.whisper_model,
                self.settings.wake_threshold, self.settings.speech_timeout_seconds,
                self.settings.silence_seconds,
            )
            self.voice.speak(f"{self.settings.assistant_name} is ready.", monitor_interrupt=False)
            while True:
                self.voice.listen_for_wake()
                self.voice.show_listening_indicator()
                try:
                    self.voice.speak("I'm listening.", monitor_interrupt=False)
                    command = self.voice.listen_for_command()
                finally:
                    self.voice.hide_listening_indicator()
                if not command:
                    self.voice.speak("I didn't catch that. Say the wake word when you want to try again.")
                    continue
                self.handle(command)
                while self.settings.followup_timeout_seconds > 0:
                    followup = self.voice.listen_for_followup(self.settings.followup_timeout_seconds)
                    if not followup:
                        break
                    self.handle(followup)
        except KeyboardInterrupt:
            print("Assistant stopped.")
        except Exception as exc:
            message = f"Startup or audio error: {exc}"
            print(message)
            if self.voice:
                self.voice.speak(message)
        finally:
            if self.voice:
                self.voice.close()

    def handle(self, command: str, interrupt_depth: int = 0) -> None:
        assert self.voice is not None
        print(f"You: {command}")
        if command.strip().lower() in {"stop", "please stop", "stop talking", "stop assistant",
                                      "stop jarvis", "stop tusk"}:
            self.voice.speak("Stopping.", monitor_interrupt=False)
            return
        if interrupt_depth > 4:
            self.voice.speak("I heard several interruptions. Say the wake word when you're ready to continue.",
                             monitor_interrupt=False)
            return
        try:
            intent = self.parser.parse(command)
            if intent.action == "computer":
                result = self._execute_computer(intent.query or command, command)
            else:
                result, risky = self.actions.execute(intent)
            if intent.action != "computer" and risky:
                interruption = self.voice.speak(
                    "This request may send a message, place a call, or delete data. "
                    "Please say confirm to continue, or cancel to stop."
                )
                if interruption:
                    self.parser.remember(command, "The workflow was not sent because a new command interrupted confirmation.")
                    if interruption != "stop":
                        self.handle(interruption, interrupt_depth + 1)
                    return
                answer = self.voice.listen_for_command().lower().strip()
                if answer not in {"confirm", "yes, confirm", "yes"}:
                    result = "Cancelled. Nothing was sent or deleted."
                else:
                    result = self.actions.workflow(intent)
            self.parser.remember(command, result)
            interruption = self.voice.speak(result)
            if interruption and interruption != "stop":
                self.handle(interruption, interrupt_depth + 1)
        except requests.RequestException:
            self.voice.speak("I can't reach the local language model. Start Ollama and try again.")
        except IntentError as exc:
            self.voice.speak(str(exc))
        except Exception as exc:
            print(f"Request error: {exc}")
            self.voice.speak("That request failed. Check the setup guide or console message.")

    def _execute_computer(self, goal: str, command: str) -> str:
        try:
            if self.computer_agent is None:
                from assistant.computer import DesktopAgent
                self.computer_agent = DesktopAgent(self.settings.ollama_url, self.settings.vision_model)
            assert self.voice is not None
            return self.computer_agent.execute(goal, self.parser.history, self._confirm_computer_action,
                                               spoken_command=command)
        except requests.RequestException as exc:
            print(f"Screen model request failed ({type(exc).__name__}): {exc}", flush=True)
            if isinstance(exc, requests.Timeout):
                return "Ollama took too long to inspect the screen. Keep Ollama running and try again."
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                detail = exc.response.text.strip().replace("\n", " ")[:180]
                return f"Ollama rejected the screen request: {detail or exc.response.status_code}."
            return ("Ollama disconnected while inspecting the screen. Start or restart Ollama, "
                    "then try the capture command again.")
        except ImportError as exc:
            return ("Desktop control packages are missing. In the active virtual environment run: "
                    "python -m pip install -e .")
        except Exception as exc:
            return str(exc) or "I couldn't complete that desktop task."

    def _confirm_computer_action(self, description: str) -> bool:
        assert self.voice is not None
        interruption = self.voice.speak(
            f"This action will {description}. Say confirm to continue, or cancel."
        )
        answer = interruption or self.voice.listen_for_command()
        return answer.strip().lower() in {"confirm", "yes", "yes confirm", "confirm it"}

    def _check_ollama(self) -> None:
        response = requests.get(self.settings.ollama_url.rstrip("/") + "/api/tags", timeout=4)
        response.raise_for_status()
        models = [item.get("name", "") for item in response.json().get("models", [])]
        if not any(name == self.settings.ollama_model or name.startswith(self.settings.ollama_model + ":")
                   for name in models):
            raise RuntimeError(f"Ollama model {self.settings.ollama_model} is not installed. "
                               f"Run: ollama pull {self.settings.ollama_model}")
