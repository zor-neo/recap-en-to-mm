"""OpenRouter Gemini TTS adapter for Recap Smart Sync.

OpenRouter's Gemini TTS route requires an OpenRouter API key and raw PCM output.
This adapter wraps that PCM as WAV and returns the same 48 kHz mono WAV interface
as the other narrator engines.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import wave
from pathlib import Path
from typing import Callable

try:
    import requests
except ImportError:  # pragma: no cover - dependency is declared in requirements.txt
    requests = None

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
API_URL = "https://openrouter.ai/api/v1/audio/speech"
DEFAULT_MODEL = "google/gemini-3.8-flash-lite-tts"
PCM_SAMPLE_RATE = 24000
SUPPORTED_VOICES = {
    "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
    "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
    "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
    "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
    "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
}


class OpenRouterTTSEngine:
    """Drop-in TTS engine selected as a Gemini-key alternative in Smart Sync."""

    def __init__(self, *, ffmpeg: str, work_dir: Path, rate: str, env_file: str, direction: str = "",
                 log: Callable[[str], None] = print) -> None:
        self.ffmpeg, self.work_dir, self.log = ffmpeg, Path(work_dir), log
        self.rate = int(str(rate or "+0%").strip().rstrip("%"))
        self.direction = str(direction or "").strip()
        self.env_file = env_file

        from dotenv import dotenv_values
        values = dotenv_values(env_file) if env_file and Path(env_file).is_file() else {}

        def setting(name: str) -> str:
            return str(values.get(name) or os.getenv(name) or "").strip()

        self.api_key = setting("OPENROUTER_API_KEY") or setting("AI_API_KEY")
        if not self.api_key:
            raise RuntimeError(
                "OpenRouter Gemini TTS requires OPENROUTER_API_KEY in the selected .env. "
                "A Google GEMINI_API_KEY cannot authenticate to OpenRouter."
            )
        self.model = setting("OPENROUTER_TTS_MODEL") or DEFAULT_MODEL
        self.voice_override = setting("OPENROUTER_TTS_VOICE")
        if self.voice_override and self.voice_override not in SUPPORTED_VOICES:
            raise RuntimeError(
                "Unsupported OPENROUTER_TTS_VOICE '{}'. Use a Gemini TTS voice such as Kore or Charon.".format(
                    self.voice_override
                )
            )
        self.proxy = setting("AI_PROXY") or setting("GEMINI_PROXY") or setting("OPENROUTER_TTS_PROXY")
        if self.proxy.lower() in {"none", "off", "direct", "0"}:
            self.proxy = ""
        try:
            self.timeout = max(10, int(setting("OPENROUTER_TTS_TIMEOUT") or "180"))
        except ValueError:
            self.timeout = 180

    def _voice_id(self, voice: str) -> str:
        requested = str(voice or "Kore").strip()
        if requested.startswith("gemini:"):
            requested = requested.split(":", 1)[1]
        selected = self.voice_override or requested or "Kore"
        if selected not in SUPPORTED_VOICES:
            raise RuntimeError("Unsupported Gemini TTS voice '{}'.".format(selected))
        return selected

    def fingerprint(self, voice: str) -> str:
        profile = "|".join((
            "openrouter-gemini-tts-v2",
            self.model,
            self._voice_id(voice),
            str(self.rate),
            self.direction,
        ))
        return voice + "|" + hashlib.sha256(profile.encode("utf-8")).hexdigest()

    def _instructions(self) -> str:
        text = (
            "Read the input text as one Burmese narrator in a natural, native-sounding Myanmar Burmese accent. "
            "Use clear Burmese pronunciation, conversational phrasing, natural intonation, and a moderate pace. "
            "Preserve the exact words and Burmese sentence-ending particles. Do not translate, paraphrase, "
            "or add any words."
        )
        if self.direction:
            text += " Delivery direction: " + self.direction
        return text

    @staticmethod
    def _error_message(response) -> str:
        try:
            payload = response.json()
            error = payload.get("error", {})
            if isinstance(error, dict) and error.get("message"):
                return str(error["message"])
            if error:
                return str(error)
        except Exception:
            pass
        return str(getattr(response, "text", "") or "OpenRouter returned an error.").strip()

    def _generate_pcm(self, text: str, voice: str = "gemini:Kore") -> bytes:
        if requests is None:
            raise RuntimeError("requests is required for OpenRouter TTS; install requirements.txt")
        if not str(text or "").strip():
            raise ValueError("OpenRouter TTS received empty narration text.")

        voice_id = self._voice_id(voice)
        payload = {
            "model": self.model,
            "input": text,
            "voice": voice_id,
            "response_format": "pcm",
            "instructions": self._instructions(),
        }
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "Accept": "audio/pcm",
        }
        proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None
        try:
            response = requests.post(
                API_URL,
                json=payload,
                headers=headers,
                proxies=proxies,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            response = getattr(exc, "response", None)
            detail = self._error_message(response) if response is not None else str(exc)
            status = getattr(response, "status_code", "") if response is not None else ""
            raise RuntimeError("OpenRouter Gemini TTS request failed {}: {}".format(status, detail)) from exc

        content_type = str(getattr(response, "headers", {}).get("Content-Type", "")).lower()
        if "application/json" in content_type:
            raise RuntimeError("OpenRouter Gemini TTS returned an error: {}".format(self._error_message(response)))
        pcm = bytes(response.content or b"")
        if not pcm:
            raise RuntimeError("OpenRouter Gemini TTS returned no PCM audio.")
        if len(pcm) % 2:
            raise RuntimeError("OpenRouter Gemini TTS returned PCM with an invalid 16-bit sample length.")
        return pcm

    def generate_channel99_voice(self, text: str, voice: str) -> Path:
        """Return one cached 48 kHz mono WAV segment, matching the existing engine contract."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha1(f"{self.fingerprint(voice)}|{text}".encode("utf-8")).hexdigest()[:16]
        out = self.work_dir / f"openrouter_{key}.wav"
        if out.is_file() and out.stat().st_size > 1000:
            return out

        pcm = self._generate_pcm(text, voice)
        if len(pcm) % 2:
            raise RuntimeError("OpenRouter Gemini TTS returned an invalid PCM frame.")
        raw = out.with_suffix(".raw.wav")
        try:
            with wave.open(str(raw), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(PCM_SAMPLE_RATE)
                wav_file.writeframes(pcm)

            trim = (
                "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse,"
                "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.12,areverse"
            )
            tempo = f",atempo={max(0.5, min(2.0, 1 + self.rate / 100)):.3f}" if self.rate else ""
            subprocess.run(
                [self.ffmpeg, "-y", "-v", "error", "-i", str(raw), "-af", trim + tempo,
                 "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(out)],
                check=True,
                creationflags=NO_WINDOW,
            )
        finally:
            raw.unlink(missing_ok=True)
        if not out.is_file() or out.stat().st_size <= 1000:
            raise RuntimeError("OpenRouter Gemini TTS did not produce a usable WAV segment.")
        return out
