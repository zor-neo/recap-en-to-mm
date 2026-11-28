from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from bgm_planner import evaluate_bgm_cues, load_bgm_catalog


class BGMPlannerTests(unittest.TestCase):
    def _library(self, root: Path) -> dict:
        bgm_dir = root / "BGMs"
        bgm_dir.mkdir(parents=True, exist_ok=True)
        (bgm_dir / "bgm1.mp3").write_bytes(b"catalog test audio 1")
        (bgm_dir / "bgm2.mp3").write_bytes(b"catalog test audio 2")
        data = {
            "schema_version": 1,
            "tracks": [
                {"id": "bgm1", "file": "bgm1.mp3", "runtime_enabled": True,
                 "music": {"family": "neutral", "mood_tags": ["focused"], "intensity_min_10": 1,
                           "intensity_max_10": 4, "genre_tags": ["documentary"], "instrument_tags": ["piano"]}},
                {"id": "bgm2", "file": "bgm2.mp3", "runtime_enabled": True,
                 "music": {"family": "suspense", "mood_tags": ["uneasy"], "intensity_min_10": 2,
                           "intensity_max_10": 5, "genre_tags": ["mystery"], "instrument_tags": ["cello"]}},
            ],
        }
        (bgm_dir / "bgm_library.json").write_text(json.dumps(data), encoding="utf-8")
        return load_bgm_catalog(root)

    @staticmethod
    def _units() -> list[dict]:
        return [
            {"id": 1, "speech_start": 0.0, "speech_end": 60.0, "source_text": "A quiet investigator studies the evidence."},
            {"id": 2, "speech_start": 60.0, "speech_end": 120.0, "source_text": "The evidence continues to point to a hidden motive."},
        ]

    def test_same_track_is_allowed_and_cached_windows_resume_without_api_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            catalog = self._library(root)
            cache = root / "job" / "bgm_cue_plan.json"
            prompts: list[str] = []

            def choose(_ai, prompt: str, *, log):
                prompts.append(prompt)
                return {"music_allowed": True, "mood": "calm exposition",
                        "mood_tags": ["documentary", "neutral", "focused"], "intensity_0_10": 2,
                        "confidence_0_1": 0.91, "reason": "The exposition remains restrained."}

            result = evaluate_bgm_cues(
                object(), self._units(), catalog, cache_path=cache, source_fingerprint="source-v1",
                story_context="A quiet mystery about a hidden motive and later pursuit.",
                request_json=choose, log=lambda _message: None, should_stop=lambda: False,
            )
            self.assertEqual(len(result["cues"]), 2)
            self.assertEqual([cue["track_id"] for cue in result["cues"]], ["bgm1", "bgm1"])
            self.assertIn("GLOBAL STORY CONTEXT", prompts[0])
            self.assertIn("hidden motive", prompts[0])
            self.assertIn("PREVIOUS WINDOW'S CHOICE: bgm1", prompts[1])
            self.assertTrue(cache.is_file())

            reused = evaluate_bgm_cues(
                object(), self._units(), catalog, cache_path=cache, source_fingerprint="source-v1",
                story_context="A quiet mystery about a hidden motive and later pursuit.",
                request_json=lambda *_args, **_kwargs: self.fail("cached BGM reasoning should not call the API"),
                log=lambda _message: None, should_stop=lambda: False,
            )
            self.assertEqual(reused["cues"], result["cues"])

            changed = evaluate_bgm_cues(
                object(), self._units(), catalog, cache_path=cache, source_fingerprint="source-v1",
                story_context="The overall story is now a hopeful recovery and reunion.",
                request_json=lambda *_args, **_kwargs: {
                    "music_allowed": True, "mood": "quiet unease", "mood_tags": ["mystery", "uneasy"],
                    "intensity_0_10": 4, "confidence_0_1": 0.9,
                },
                log=lambda _message: None, should_stop=lambda: False,
            )
            self.assertEqual([cue["track_id"] for cue in changed["cues"]], ["bgm2", "bgm2"])

    def test_low_confidence_or_disallowed_context_falls_back_to_silence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            catalog = self._library(root)
            result = evaluate_bgm_cues(
                object(), self._units()[:1], catalog, cache_path=root / "bgm.json", source_fingerprint="fp",
                request_json=lambda *_args, **_kwargs: {
                    "music_allowed": True, "mood_tags": ["mystery"], "intensity_0_10": 4,
                    "confidence_0_1": 0.2,
                },
                log=lambda _message: None, should_stop=lambda: False,
            )
            self.assertEqual(result["cues"][0]["track_id"], "none")

            low = evaluate_bgm_cues(
                object(), self._units()[:1], catalog, cache_path=root / "bgm-low.json", source_fingerprint="fp2",
                request_json=lambda *_args, **_kwargs: {
                    "music_allowed": False, "mood_tags": ["neutral"], "intensity_0_10": 2,
                    "confidence_0_1": 0.9,
                },
                log=lambda _message: None, should_stop=lambda: False,
            )
            self.assertEqual(low["cues"][0]["track_id"], "none")

    def test_path_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bgm_dir = root / "BGMs"
            bgm_dir.mkdir()
            outside = root / "outside.mp3"
            outside.write_bytes(b"outside")
            (bgm_dir / "bgm_library.json").write_text(json.dumps({"tracks": [
                {"id": "escape", "file": "../outside.mp3", "runtime_enabled": True}
            ]}), encoding="utf-8")
            catalog = load_bgm_catalog(root)
            self.assertEqual(catalog["tracks"], [])


if __name__ == "__main__":
    unittest.main()
