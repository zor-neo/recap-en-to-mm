"""OpenRouter Gemini TTS routing and audio adapter tests; no live API calls."""
from __future__ import annotations

import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import core  # noqa: E402
import openrouter_tts  # noqa: E402


def write_env(folder: str, contents: str) -> str:
    path = Path(folder) / ".env"
    path.write_text(contents, encoding="utf-8")
    return str(path)


class OpenRouterRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = write_env(
            self.temp.name,
            "OPENROUTER_API_KEY=test-openrouter-key\n"
            "OPENROUTER_TTS_MODEL=google/gemini-3.8-flash-lite-tts\n",
        )
        self.engine = openrouter_tts.OpenRouterTTSEngine(
            ffmpeg="ffmpeg",
            work_dir=Path(self.temp.name) / "work",
            rate="+0%",
            env_file=self.env,
            log=lambda *_: None,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_uses_openrouter_speech_endpoint_and_pcm_model_request(self):
        response = mock.Mock()
        response.content = b"\x00\x00" * 512
        response.headers = {"Content-Type": "audio/pcm"}
        response.raise_for_status.return_value = None
        with mock.patch.object(openrouter_tts.requests, "post", return_value=response) as post:
            pcm = self.engine._generate_pcm("မင်္ဂလာပါ။", "gemini:Charon")

        self.assertEqual(pcm, response.content)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://openrouter.ai/api/v1/audio/speech")
        payload = kwargs["json"]
        self.assertEqual(payload["model"], "google/gemini-3.8-flash-lite-tts")
        self.assertEqual(payload["input"], "မင်္ဂလာပါ။")
        self.assertEqual(payload["voice"], "Charon")
        self.assertEqual(payload["response_format"], "pcm")
        self.assertIn("natural, native-sounding Myanmar Burmese", payload["instructions"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-openrouter-key")
        self.assertNotIn("stream", kwargs)

    def test_selected_gemini_voice_is_used_unless_explicit_override_is_set(self):
        self.assertEqual(self.engine._voice_id("gemini:Kore"), "Kore")
        self.assertEqual(self.engine._voice_id("gemini:Charon"), "Charon")

    def test_pcm_is_wrapped_and_cached_as_the_existing_wav_contract(self):
        pcm = b"\x01\x00" * 24000
        calls = []

        def fake_ffmpeg(command, **kwargs):
            calls.append(command)
            output = Path(command[-1])
            with wave.open(str(output), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(48000)
                wav_file.writeframes(b"\x00\x00" * 48000)

        with mock.patch.object(self.engine, "_generate_pcm", return_value=pcm) as generate:
            with mock.patch.object(openrouter_tts.subprocess, "run", side_effect=fake_ffmpeg):
                first = self.engine.generate_channel99_voice("မင်္ဂလာပါ။", "gemini:Kore")
                second = self.engine.generate_channel99_voice("မင်္ဂလာပါ။", "gemini:Kore")

        self.assertEqual(first, second)
        self.assertTrue(first.is_file())
        self.assertGreater(first.stat().st_size, 1000)
        generate.assert_called_once_with("မင်္ဂလာပါ။", "gemini:Kore")
        self.assertEqual(len(calls), 1)
        self.assertIn("-ar", calls[0])
        raw_path = Path(calls[0][calls[0].index("-i") + 1])
        self.assertFalse(raw_path.exists())

    def test_requires_openrouter_key_not_google_key(self):
        env = write_env(self.temp.name, "GEMINI_API_KEY=google-key-only\n")
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "", "AI_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "Google GEMINI_API_KEY cannot authenticate"):
                openrouter_tts.OpenRouterTTSEngine(
                    ffmpeg="ffmpeg", work_dir=Path(self.temp.name), rate="+0%", env_file=env,
                    log=lambda *_: None,
                )


class ProviderSelectionTests(unittest.TestCase):
    def test_auto_prefers_google_key_then_uses_openrouter_as_alternative(self):
        self.assertEqual(
            core.select_tts_provider("gemini:Kore", {"GEMINI_API_KEY": "g", "OPENROUTER_API_KEY": "o"}),
            "gemini",
        )
        self.assertEqual(
            core.select_tts_provider("gemini:Kore", {"OPENROUTER_API_KEY": "o"}),
            "openrouter",
        )

    def test_openrouter_can_be_forced_even_when_google_key_exists(self):
        self.assertEqual(
            core.select_tts_provider(
                "gemini:Kore",
                {"GEMINI_TTS_PROVIDER": "openrouter", "GEMINI_API_KEY": "g", "OPENROUTER_API_KEY": "o"},
            ),
            "openrouter",
        )

    def test_forced_openrouter_requires_an_openrouter_key(self):
        with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
            core.select_tts_provider("gemini:Kore", {"GEMINI_TTS_PROVIDER": "openrouter"})

    def test_non_gemini_voice_stays_on_edge(self):
        self.assertEqual(core.select_tts_provider("my-MM-ThihaNeural", {}), "edge_tts")


if __name__ == "__main__":
    unittest.main()
