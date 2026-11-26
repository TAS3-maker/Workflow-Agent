from __future__ import annotations

import queue
import re
import subprocess
import sys
import tempfile
import time
import wave
from collections import deque
from difflib import SequenceMatcher

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from openwakeword.model import Model
from openwakeword.utils import download_models
from assistant.listening_overlay import ListeningOverlay


_TTS_WORKER = """
import sys
import pyttsx3

engine = pyttsx3.init('sapi5')
engine.setProperty('rate', 160)
engine.setProperty('volume', 1.0)
engine.save_to_file(sys.argv[1], sys.argv[2])
engine.runAndWait()
"""


class VoiceIO:
    SAMPLE_RATE = 16000
    FRAME_SAMPLES = 1280  # openWakeWord expects 80 ms frames at 16 kHz.
    FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE

    def __init__(self, wake_word: str, whisper_name: str, threshold: float,
                 timeout_seconds: int, silence_seconds: float) -> None:
        self.wake_word = wake_word
        self.threshold = threshold
        self.timeout_seconds = timeout_seconds
        self.silence_seconds = silence_seconds
        self.audio_frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=50)
        # The pip package does not include its pretrained wake-word and audio
        # feature models. Download the selected official assets on first launch.
        try:
            download_models([wake_word])
        except Exception as exc:
            raise RuntimeError(
                "Could not download the openWakeWord model files. Check your internet "
                "connection, then restart the assistant."
            ) from exc
        self.wake = Model(wakeword_models=[wake_word], inference_framework="onnx")
        self.whisper = WhisperModel(whisper_name, device="cpu", compute_type="int8")
        # Keep one capture stream open for the assistant's whole lifetime,
        # including while a reply is being played through the speakers.
        self.microphone = sd.InputStream(
            samplerate=self.SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=self.FRAME_SAMPLES,
            callback=self._capture_audio,
        )
        self.microphone.start()
        self.listening_overlay = ListeningOverlay()

    def _capture_audio(self, indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
        """Audio callback: copy small frames into a bounded queue without blocking."""
        frame = indata.reshape(-1).copy()
        try:
            self.audio_frames.put_nowait(frame)
        except queue.Full:
            # Keep recent audio if inference briefly falls behind.
            try:
                self.audio_frames.get_nowait()
            except queue.Empty:
                pass
            try:
                self.audio_frames.put_nowait(frame)
            except queue.Full:
                pass

    def _next_frame(self, timeout: float = 0.25) -> np.ndarray | None:
        try:
            return self.audio_frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def _clear_audio(self) -> None:
        while True:
            try:
                self.audio_frames.get_nowait()
            except queue.Empty:
                return

    def close(self) -> None:
        """Release the always-open microphone when the assistant exits."""
        try:
            self.microphone.stop()
            self.microphone.close()
        finally:
            self.listening_overlay.close()

    def show_listening_indicator(self) -> None:
        self.listening_overlay.show()

    def hide_listening_indicator(self) -> None:
        self.listening_overlay.hide()

    def speak(self, text: str, monitor_interrupt: bool = True) -> str | None:
        """Speak a reply and return a user's barge-in command, if one was heard."""
        print(f"Assistant: {text}")
        wav_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_file:
                wav_path = temp_file.name
            self._render_speech(text, wav_path)
            self._clear_audio()
            interruption = self._play_wave(wav_path, text, monitor_interrupt)
            if interruption == "stop":
                self._clear_audio()
                self.speak("Stopping.", monitor_interrupt=False)
                return "stop"
            if interruption:
                return interruption
        except Exception as exc:
            details = getattr(exc, "stderr", "")
            if isinstance(details, bytes):
                details = details.decode("utf-8", errors="replace")
            print(f"Speech playback failed: {details or exc}")
        finally:
            self._clear_audio()
            if wav_path:
                try:
                    import os
                    os.remove(wav_path)
                except OSError:
                    pass
        return None

    @staticmethod
    def _render_speech(text: str, wav_path: str) -> None:
        # Render once to a temporary WAV so playback volume can be ducked while
        # the user speaks. The file is removed after playback.
        subprocess.run(
            [sys.executable, "-c", _TTS_WORKER, text, wav_path],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _play_wave(self, path: str, spoken_text: str, monitor_interrupt: bool) -> str | None:
        with wave.open(path, "rb") as speech_file:
            channels = speech_file.getnchannels()
            sample_width = speech_file.getsampwidth()
            sample_rate = speech_file.getframerate()
            raw = speech_file.readframes(speech_file.getnframes())
        if sample_width != 2 or channels not in (1, 2):
            raise ValueError("Windows speech returned an unsupported WAV format.")
        samples = np.frombuffer(raw, dtype="<i2").reshape(-1, channels)
        if not len(samples):
            raise ValueError("Windows speech returned an empty WAV file.")

        playback = {"position": 0, "gain": 1.0}

        def output_callback(outdata: np.ndarray, frames: int, time_info: object, status: object) -> None:
            start = playback["position"]
            end = min(start + frames, len(samples))
            outdata.fill(0)
            if end > start:
                chunk = samples[start:end].astype(np.float32) * playback["gain"]
                outdata[:end - start] = np.clip(chunk, -32768, 32767).astype(np.int16)
                playback["position"] = end

        mic_history: deque[np.ndarray] = deque(maxlen=30)
        last_decode = time.monotonic()
        last_new_words = last_decode
        user_command = ""
        pending_command = ""
        pending_hits = 0
        with sd.OutputStream(
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=1024,
            callback=output_callback,
        ):
            while playback["position"] < len(samples) or (user_command and time.monotonic() - last_new_words < 1.35):
                frame = self._next_frame(timeout=self.FRAME_SECONDS)
                if frame is not None:
                    mic_history.append(frame.astype(np.float32) / 32768.0)
                now = time.monotonic()
                if not monitor_interrupt or now - last_decode < 0.8 or len(mic_history) < 12:
                    continue
                last_decode = now
                audio = np.concatenate(tuple(mic_history))
                if float(np.sqrt(np.mean(np.square(audio)))) < 0.009:
                    continue
                transcript = self._transcribe_window(audio)
                candidate = self._remove_spoken_echo(transcript, spoken_text)
                if not candidate:
                    pending_command = ""
                    pending_hits = 0
                    continue
                if self._is_stop_command(candidate):
                    return "stop"
                if len(re.findall(r"[a-z]+", candidate.lower())) < 2:
                    pending_command = ""
                    pending_hits = 0
                    continue
                candidate_words = self._normalized_words(candidate)
                pending_words = self._normalized_words(pending_command)
                if (pending_words and SequenceMatcher(None, pending_words, candidate_words).ratio() >= 0.60):
                    pending_hits += 1
                    if len(candidate_words) > len(pending_words):
                        pending_command = candidate
                else:
                    pending_command = candidate
                    pending_hits = 1
                # A single noisy Whisper guess should never interrupt a spoken reply.
                if pending_hits < 2:
                    continue
                merged = self._merge_transcripts(user_command, candidate)
                if merged != user_command:
                    user_command = merged
                    last_new_words = time.monotonic()
                    # Duck the current reply while the user's command is active.
                    playback["gain"] = 0.18
        return user_command or None

    def _transcribe_window(self, audio: np.ndarray) -> str:
        segments, _ = self.whisper.transcribe(
            audio,
            language="en",
            vad_filter=True,
            beam_size=1,
            condition_on_previous_text=False,
        )
        segments = list(segments)
        if not segments:
            return ""
        if (any(segment.no_speech_prob >= 0.5 for segment in segments)
                or any(segment.avg_logprob <= -1.0 for segment in segments)):
            return ""
        return " ".join(segment.text.strip() for segment in segments).strip()

    @staticmethod
    def _remove_spoken_echo(transcript: str, spoken_text: str) -> str:
        """Discard words matching the current reply so it cannot become a command."""
        candidate = VoiceIO._normalized_words(transcript)
        reference = VoiceIO._normalized_words(spoken_text)
        if not candidate:
            return ""
        if not reference:
            return transcript
        rows, cols = len(candidate) + 1, len(reference) + 1
        table = [[0] * cols for _ in range(rows)]
        for i in range(1, rows):
            for j in range(1, cols):
                if candidate[i - 1] == reference[j - 1]:
                    table[i][j] = table[i - 1][j - 1] + 1
                else:
                    table[i][j] = max(table[i - 1][j], table[i][j - 1])
        matched: set[int] = set()
        i, j = len(candidate), len(reference)
        while i and j:
            if candidate[i - 1] == reference[j - 1]:
                matched.add(i - 1)
                i -= 1
                j -= 1
            elif table[i - 1][j] >= table[i][j - 1]:
                i -= 1
            else:
                j -= 1
        ratio = len(matched) / len(candidate)
        unmatched = [word for index, word in enumerate(candidate) if index not in matched]
        if not unmatched:
            return ""
        # One correctly heard word out of a two-word reply is often just
        # speaker echo (for example, "Opening camera" -> "opening counter").
        if ratio >= 0.35:
            # A response word or two that Whisper misheard should not become a
            # new request. Keep only words that don't match the current reply.
            return " ".join(unmatched) if len(unmatched) >= 2 else ""
        # When most recognized words are new, keep the full phrase. This also
        # preserves shared words in follow-ups such as "what about weather in Delhi?".
        if len(candidate) < 2:
            return ""
        if ratio < 0.35:
            return transcript
        return ""

    @staticmethod
    def _normalized_words(text: str) -> list[str]:
        small_numbers = {
            0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
            6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
            11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen",
            15: "fifteen", 16: "sixteen", 17: "seventeen", 18: "eighteen",
            19: "nineteen", 20: "twenty", 30: "thirty", 40: "forty",
            50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety",
        }

        def say_number(raw: str) -> str:
            try:
                number = int(raw)
            except ValueError:
                return " ".join(say_number(part) for part in raw.split(".")) + " point"
            if number < 0:
                return "minus " + say_number(str(abs(number)))
            if number <= 20 or number in small_numbers:
                return small_numbers[number]
            if number < 100:
                tens, ones = divmod(number, 10)
                return small_numbers[tens * 10] + (" " + small_numbers[ones] if ones else "")
            if number < 1000:
                hundreds, remainder = divmod(number, 100)
                return small_numbers[hundreds] + " hundred" + (" " + say_number(str(remainder)) if remainder else "")
            return " ".join(small_numbers.get(int(digit), digit) for digit in str(number))

        expanded = re.sub(
            r"\d+(?:\.\d+)?",
            lambda match: " point ".join(say_number(part) for part in match.group(0).split(".")),
            text.lower(),
        )
        return re.findall(r"[a-z]+", expanded)

    @staticmethod
    def _is_stop_command(text: str) -> bool:
        words = re.findall(r"[a-z]+", text.lower())
        return words in (["stop"], ["please", "stop"], ["stop", "please"],
                         ["stop", "talking"], ["stop", "assistant"], ["stop", "jarvis"])

    @staticmethod
    def _merge_transcripts(existing: str, new: str) -> str:
        old_words = existing.split()
        new_words = new.split()
        overlap = min(len(old_words), len(new_words))
        while overlap and old_words[-overlap:] != new_words[:overlap]:
            overlap -= 1
        return " ".join(old_words + new_words[overlap:]).strip()

    def listen_for_wake(self) -> None:
        print("Listening for 'hey tusk'...", flush=True)
        phrase_frames: list[np.ndarray] = []
        speech_started = 0.0
        last_loud = 0.0
        while True:
            audio = self._next_frame()
            if audio is None:
                continue
            prediction = self.wake.predict(audio)
            scores = [float(v) for k, v in prediction.items()
                      if self.wake_word.lower() in k.lower()]
            if scores and max(scores) >= self.threshold:
                self.wake.reset()
                return

            level = float(np.sqrt(np.mean(np.square(audio.astype(np.float32) / 32768.0))))
            now = time.monotonic()
            if level >= 0.006:
                if not phrase_frames:
                    speech_started = now
                phrase_frames.append(audio)
                last_loud = now
            elif phrase_frames:
                phrase_frames.append(audio)

            if not phrase_frames:
                continue
            elapsed = now - speech_started
            silence = now - last_loud
            if silence < 0.65 and elapsed < 3.5:
                continue

            phrase = np.concatenate(phrase_frames).astype(np.float32) / 32768.0
            segments, _ = self.whisper.transcribe(
                phrase,
                language="en",
                vad_filter=False,
                beam_size=3,
                best_of=3,
                condition_on_previous_text=False,
                hotwords="Tusk",
                max_new_tokens=12,
            )
            words = re.findall(r"[a-z]+", " ".join(segment.text for segment in segments).lower())
            phrase_heard = any(
                words[index] == "hey"
                and index + 1 < len(words)
                and SequenceMatcher(None, words[index + 1], "tusk").ratio() >= 0.65
                for index in range(len(words))
            )
            if phrase_heard:
                self.wake.reset()
                return

            phrase_frames = []
            speech_started = 0.0
            last_loud = 0.0

    def listen_for_command(self, idle_timeout_seconds: int = 6,
                           max_duration_seconds: int | None = None,
                           status_message: str = "Listening for your request...") -> str:
        print(status_message)
        self.listening_overlay.show()
        try:
            chunks: list[np.ndarray] = []
            started = time.monotonic()
            last_loud = started
            speech_started = False
            max_duration = max_duration_seconds or self.timeout_seconds
            while time.monotonic() - started < max_duration:
                chunk = self._next_frame()
                if chunk is None:
                    continue
                audio_chunk = chunk.astype(np.float32) / 32768.0
                chunks.append(audio_chunk)
                rms = float(np.sqrt(np.mean(np.square(audio_chunk))))
                now = time.monotonic()
                if rms > 0.012:
                    speech_started = True
                    last_loud = now
                elif speech_started and now - last_loud >= self.silence_seconds:
                    break
                elif not speech_started and now - started >= idle_timeout_seconds:
                    break
            audio = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
            segments, _ = self.whisper.transcribe(audio, language="en", vad_filter=True,
                                                   beam_size=1, condition_on_previous_text=False)
            segments = list(segments)
            if (not segments
                    or any(segment.no_speech_prob >= 0.5 for segment in segments)
                    or any(segment.avg_logprob <= -1.0 for segment in segments)):
                return ""
            return " ".join(segment.text.strip() for segment in segments).strip()
        finally:
            self.listening_overlay.hide()

    def listen_for_followup(self, idle_timeout_seconds: int) -> str:
        return self.listen_for_command(
            idle_timeout_seconds=idle_timeout_seconds,
            max_duration_seconds=self.timeout_seconds + idle_timeout_seconds,
            status_message=(f"Listening for a follow-up ({idle_timeout_seconds} seconds; "
                            "no wake word needed)..."),
        )
