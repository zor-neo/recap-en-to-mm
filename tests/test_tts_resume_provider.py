from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from core import (
    audio_segment_cache_reusable,
    map_video_time_to_audio_time,
    replace_audio_atomically,
    segment_content_fingerprint,
    segment_fingerprint,
)


class TTSFallbackResumeTests(unittest.TestCase):
    def test_completed_google_audio_is_reused_after_saved_openrouter_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            wav = Path(temp) / "completed-google.wav"
            wav.write_bytes(b"w" * 2001)
            segment = {"video_start": 1.0, "video_end": 4.0, "narration": "Myanmar line one."}
            old = {
                "fingerprint": segment_fingerprint(segment, "gemini:Kore"),
                "text": segment["narration"],
                "video_start": segment["video_start"],
                "video_end": segment["video_end"],
                "tts_provider": "google",
            }
            expected_openrouter = segment_fingerprint(segment, "gemini:Kore|openrouter")
            self.assertNotEqual(old["fingerprint"], expected_openrouter)
            self.assertTrue(audio_segment_cache_reusable(
                old, wav, expected_openrouter, segment_content_fingerprint(segment), allow_cross_provider=True,
            ))
            self.assertFalse(audio_segment_cache_reusable(
                old, wav, expected_openrouter, segment_content_fingerprint(segment), allow_cross_provider=False,
            ))

    def test_changed_text_or_missing_audio_is_not_reused_across_providers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            wav = Path(temp) / "completed.wav"
            wav.write_bytes(b"w" * 2001)
            segment = {"video_start": 1.0, "video_end": 4.0, "narration": "Updated Myanmar line."}
            old = {"fingerprint": "old-provider", "text": "Earlier narration.",
                   "video_start": 1.0, "video_end": 4.0}
            self.assertFalse(audio_segment_cache_reusable(
                old, wav, "new-provider", segment_content_fingerprint(segment), allow_cross_provider=True,
            ))
            wav.unlink()
            self.assertFalse(audio_segment_cache_reusable(
                old, wav, "new-provider", segment_content_fingerprint(segment), allow_cross_provider=True,
            ))

    def test_exact_provider_fingerprint_still_reuses_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            wav = Path(temp) / "same-provider.wav"
            wav.write_bytes(b"w" * 2001)
            segment = {"video_start": 0.0, "video_end": 2.0, "narration": "Same voice."}
            fp = segment_fingerprint(segment, "my-MM-ThihaNeural")
            self.assertTrue(audio_segment_cache_reusable(
                {"fingerprint": fp}, wav, fp, segment_content_fingerprint(segment), allow_cross_provider=False,
            ))

    def test_bulk_translation_edit_invalidates_only_the_changed_line(self) -> None:
        voice = "my-MM-ThihaNeural|edge-tts-v1|rate=+0%|pitch=+0Hz"
        original = [
            {"video_start": 0.0, "video_end": 2.0, "narration": "ပထမစာကြောင်း။"},
            {"video_start": 2.0, "video_end": 4.0, "narration": "ဒုတိယစာကြောင်း။"},
        ]
        updated = [dict(original[0], narration="ပထမစာကြောင်း အသစ်။"), dict(original[1])]
        with tempfile.TemporaryDirectory() as temp:
            records = []
            paths = []
            for index, segment in enumerate(original, 1):
                path = Path(temp) / f"line-{index}.wav"
                path.write_bytes(b"w" * 2001)
                paths.append(path)
                records.append({"fingerprint": segment_fingerprint(segment, voice)})
            reusable = [
                audio_segment_cache_reusable(
                    records[index], paths[index], segment_fingerprint(segment, voice),
                    segment_content_fingerprint(segment), allow_cross_provider=False,
                )
                for index, segment in enumerate(updated)
            ]
        self.assertEqual(reusable, [False, True])

    def test_invalid_new_audio_keeps_the_old_cached_clip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            produced, destination = root / "new.wav", root / "line.wav"
            produced.write_bytes(b"new audio")
            destination.write_bytes(b"old good audio")
            with patch("core.probe_duration", return_value=0.0):
                with self.assertRaisesRegex(RuntimeError, "duration invalid"):
                    replace_audio_atomically(produced, destination, "ffprobe")
            self.assertEqual(destination.read_bytes(), b"old good audio")
            self.assertEqual(list(root.glob(".line.*.pending.wav")), [])

    def test_valid_new_audio_atomically_replaces_the_old_cached_clip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            produced, destination = root / "new.wav", root / "line.wav"
            produced.write_bytes(b"new audio")
            destination.write_bytes(b"old good audio")
            with patch("core.probe_duration", return_value=1.25):
                duration = replace_audio_atomically(produced, destination, "ffprobe")
            self.assertEqual(duration, 1.25)
            self.assertEqual(destination.read_bytes(), b"new audio")
            self.assertEqual(list(root.glob(".line.*.pending.wav")), [])

    def test_source_cues_map_piecewise_to_tts_audio_time(self) -> None:
        timing = [
            {"video_start": 0.0, "video_end": 10.0, "audio_start": 0.0, "audio_end": 5.0},
            {"video_start": 10.0, "video_end": 20.0, "audio_start": 5.0, "audio_end": 13.0},
        ]
        self.assertAlmostEqual(map_video_time_to_audio_time(5.0, timing), 2.5)
        self.assertAlmostEqual(map_video_time_to_audio_time(15.0, timing), 9.0)
        self.assertAlmostEqual(map_video_time_to_audio_time(25.0, timing), 13.0)


if __name__ == "__main__":
    unittest.main()
