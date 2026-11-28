from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from recap_planner import PLANNER_MODE, _source_fingerprint_for_mode  # noqa: E402
from whisper_json_sync import (  # noqa: E402
    BASELINE_FILENAME,
    WhisperJsonEditError,
    apply_whisper_json_edits_to_job,
    prepare_whisper_json_for_edit,
    preview_whisper_json_edits,
)


class WhisperJsonSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.job = self.root / "job"
        self.job.mkdir()
        self.source = self.root / "movie.mp4"
        self.source.write_bytes(b"source video bytes")
        self.transcript = {
            "backend": "faster-whisper",
            "model": "small.en",
            "language": "en",
            "language_probability": 0.99,
            "source_title": "Example Movie",
            "text": "Todd walks in. The next person answers.",
            "segments": [
                {"id": 0, "start": 1.0, "end": 2.0, "text": "Todd walks in.",
                 "words": [{"text": "Todd", "start": 1.0, "end": 1.3},
                           {"text": "walks", "start": 1.3, "end": 1.6},
                           {"text": "in.", "start": 1.6, "end": 2.0}]},
                {"id": 1, "start": 2.4, "end": 3.2, "text": "The next person answers.",
                 "words": [{"text": "The", "start": 2.4, "end": 2.55},
                           {"text": "next", "start": 2.55, "end": 2.72},
                           {"text": "person", "start": 2.72, "end": 2.95},
                           {"text": "answers.", "start": 2.95, "end": 3.2}]},
            ],
        }
        self._write_json(self.job / "whisper_transcript.json", self.transcript)
        self._write_text(self.job / "whisper_transcript.txt", self.transcript["text"])
        mode = f"{PLANNER_MODE}|en_to_mm|whisper:small.en:en"
        fingerprint = _source_fingerprint_for_mode(self.source, mode)
        self._write_json(self.job / "planner_checkpoint.json", {
            "version": 1,
            "planner_mode": PLANNER_MODE,
            "translation_direction": "en_to_mm",
            "source_path": str(self.source),
            "source_fingerprint": fingerprint,
            "transcript_ready": True,
            "context_ready": True,
            "translation_ready": True,
            "plan_ready": True,
        })
        self._write_json(self.job / "atomic_units.json", {"units": ["cached units"]})
        self._write_json(self.job / "story_context.json", {"context": "cached"})
        self._write_json(self.job / "story_context_checkpoint.json", {"context": "cached"})
        self._write_json(self.job / "bgm_cue_plan.json", {"cues": ["cached"]})
        self._write_json(self.job / "smart_sync_plan.json", {"segments": [{"id": 1}]})
        self.translation_bytes = b'{"items":[{"id":1,"translation":"cached Burmese"}]}\n'
        (self.job / "timestamp_translations.json").write_bytes(self.translation_bytes)
        self.audio_dir = self.job / "edge_tts_smart_sync"
        (self.audio_dir / "tts_parts").mkdir(parents=True)
        (self.audio_dir / "video_parts").mkdir(parents=True)
        (self.audio_dir / "checkpoint.json").write_text("audio checkpoint", encoding="utf-8")
        (self.audio_dir / "tts_parts" / "S0001.wav").write_bytes(b"cached audio")
        (self.audio_dir / "video_parts" / "S0001.mp4").write_bytes(b"cached video")

    @staticmethod
    def _write_json(path: Path, value: dict) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _write_text(path: Path, value: str) -> None:
        path.write_text(value + "\n", encoding="utf-8")

    def _seed_baseline(self) -> Path:
        path = prepare_whisper_json_for_edit(self.job)
        self.assertEqual(path, self.job / "whisper_transcript.json")
        self.assertTrue((self.job / BASELINE_FILENAME).is_file())
        return path

    def _edit_segment_text(self, index: int, value: str) -> None:
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"][index]["text"] = value
        # The app should regenerate this convenience field from segments[].text.
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_prepare_creates_baseline_only_when_mirrors_are_synchronized(self) -> None:
        path = self._seed_baseline()
        saved = json.loads((self.job / BASELINE_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(path.name, "whisper_transcript.json")
        self.assertEqual(saved, self.transcript)

    def test_preview_and_apply_only_segment_text_updates_mirrors_and_preserves_timing(self) -> None:
        self._seed_baseline()
        self._edit_segment_text(0, "Toddie walks inside.")
        preview = preview_whisper_json_edits(self.job)
        self.assertEqual(len(preview.changes), 1)
        self.assertEqual(preview.changes[0].transcript_id, 0)
        self.assertEqual(preview.updated_transcript["text"], "Toddie walks inside. The next person answers.")
        changed = preview.updated_transcript["segments"][0]
        self.assertEqual((changed["start"], changed["end"]), (1.0, 2.0))
        self.assertEqual(changed["words"], [])
        self.assertFalse(preview.changes[0].word_timing_preserved)
        self.assertTrue(changed["manual_text_edit"])
        self.assertEqual(preview.updated_transcript["segments"][1]["words"], self.transcript["segments"][1]["words"])

        result = apply_whisper_json_edits_to_job(
            self.job,
            expected_transcript_signature=preview.transcript_signature,
            expected_baseline_signature=preview.baseline_signature,
        )
        self.assertEqual(len(result.preview.changes), 1)
        self.assertIn("smart_sync_plan.json", result.invalidated_files)
        self.assertIn("atomic_units.json", result.invalidated_files)
        self.assertTrue((result.backup_dir / "whisper_transcript.json").is_file())
        self.assertTrue((result.backup_dir / BASELINE_FILENAME).is_file())
        saved = json.loads((self.job / "whisper_transcript.json").read_text(encoding="utf-8"))
        baseline = json.loads((self.job / BASELINE_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(saved, baseline)
        self.assertEqual(saved["text"], preview.updated_transcript["text"])
        self.assertIn("Toddie", (self.job / "whisper_transcript.txt").read_text(encoding="utf-8"))
        self.assertFalse((self.job / "smart_sync_plan.json").exists())
        self.assertFalse((self.job / "story_context_checkpoint.json").exists())
        self.assertEqual((self.job / "timestamp_translations.json").read_bytes(), self.translation_bytes)
        self.assertTrue((self.audio_dir / "checkpoint.json").is_file())
        self.assertTrue((self.audio_dir / "tts_parts" / "S0001.wav").is_file())
        self.assertTrue((self.audio_dir / "video_parts" / "S0001.mp4").is_file())
        state = json.loads((self.job / "planner_checkpoint.json").read_text(encoding="utf-8"))
        self.assertTrue(state["transcript_ready"])
        self.assertFalse(state["context_ready"])
        self.assertFalse(state["translation_ready"])
        self.assertFalse(state["plan_ready"])

    def test_ctrl_f2_replacement_updates_sentence_and_words_and_preserves_matching_times(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["text"] = "Toddie walks in. The next person answers."
        data["source_title"] = "Toddie Example Movie"
        data["segments"][0]["text"] = "Toddie walks in."
        data["segments"][0]["words"][0]["text"] = "Toddie"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        preview = preview_whisper_json_edits(self.job)
        self.assertEqual(len(preview.changes), 1)
        self.assertTrue(preview.source_title_restored)
        self.assertEqual(preview.updated_transcript["source_title"], "Example Movie")
        self.assertTrue(preview.changes[0].word_timing_preserved)
        preview_words = preview.updated_transcript["segments"][0]["words"]
        self.assertEqual([word["text"] for word in preview_words], ["Toddie", "walks", "in."])
        self.assertEqual((preview_words[0]["start"], preview_words[0]["end"]), (1.0, 1.3))

        apply_whisper_json_edits_to_job(self.job)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["text"], "Toddie walks in. The next person answers.")
        self.assertEqual(saved["source_title"], "Example Movie")
        self.assertEqual(saved["segments"][0]["words"][0]["text"], "Toddie")
        self.assertEqual((saved["segments"][0]["words"][0]["start"],
                          saved["segments"][0]["words"][0]["end"]), (1.0, 1.3))

    def test_word_text_only_change_requires_matching_sentence_change(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"][0]["words"][0]["text"] = "Toddie"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaisesRegex(WhisperJsonEditError, "word text changed but segment text did not"):
            preview_whisper_json_edits(self.job)

    def test_ctrl_f2_text_replacement_with_mismatched_words_falls_back_safely(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"][0]["text"] = "Toddie walks outside."
        data["segments"][0]["words"][0]["text"] = "Toddie"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        preview = preview_whisper_json_edits(self.job)
        self.assertFalse(preview.changes[0].word_timing_preserved)
        self.assertEqual(preview.updated_transcript["segments"][0]["words"], [])
        self.assertEqual((preview.updated_transcript["segments"][0]["start"],
                          preview.updated_transcript["segments"][0]["end"]), (1.0, 2.0))

    def test_word_timestamps_remain_protected_during_ctrl_f2_edit(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"][0]["text"] = "Toddie walks in."
        data["segments"][0]["words"][0]["text"] = "Toddie"
        data["segments"][0]["words"][0]["end"] = 1.4
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaisesRegex(WhisperJsonEditError, "keep word timestamps"):
            preview_whisper_json_edits(self.job)

    def test_only_text_changes_are_allowed(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"][0]["start"] = 1.2
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(WhisperJsonEditError, "field 'start' changed"):
            preview_whisper_json_edits(self.job)
        self.assertTrue((self.job / "smart_sync_plan.json").is_file())

    def test_segment_count_and_other_metadata_changes_are_rejected(self) -> None:
        self._seed_baseline()
        path = self.job / "whisper_transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["segments"].pop()
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(WhisperJsonEditError, "add, remove, or reorder"):
            preview_whisper_json_edits(self.job)

    def test_stale_source_video_is_rejected(self) -> None:
        self._seed_baseline()
        self.source.write_bytes(b"different source")
        with self.assertRaisesRegex(WhisperJsonEditError, "source video has changed"):
            preview_whisper_json_edits(self.job)

    def test_legacy_baseline_is_not_seeded_from_an_already_edited_transcript(self) -> None:
        self._edit_segment_text(0, "Toddie walks in.")
        with self.assertRaisesRegex(WhisperJsonEditError, "mirrors do not match"):
            prepare_whisper_json_for_edit(self.job)
        self.assertFalse((self.job / BASELINE_FILENAME).exists())

    def test_apply_rejects_file_changed_after_preview(self) -> None:
        self._seed_baseline()
        self._edit_segment_text(0, "Toddie walks in.")
        preview = preview_whisper_json_edits(self.job)
        self._edit_segment_text(0, "Toddie enters the room.")
        with self.assertRaisesRegex(WhisperJsonEditError, "changed after preview"):
            apply_whisper_json_edits_to_job(self.job, expected_transcript_signature=preview.transcript_signature)
        self.assertTrue((self.job / "smart_sync_plan.json").is_file())

    def test_second_edit_uses_updated_baseline(self) -> None:
        self._seed_baseline()
        self._edit_segment_text(0, "Toddie walks in.")
        apply_whisper_json_edits_to_job(self.job)
        self._edit_segment_text(1, "The other person replies.")
        preview = preview_whisper_json_edits(self.job)
        self.assertEqual(len(preview.changes), 1)
        self.assertEqual(preview.changes[0].old_text, "The next person answers.")

    def test_failed_write_restores_transcript_and_plan(self) -> None:
        self._seed_baseline()
        self._edit_segment_text(0, "Toddie walks in.")
        original_transcript = (self.job / "whisper_transcript.json").read_bytes()
        original_plan = (self.job / "smart_sync_plan.json").read_bytes()
        with patch("whisper_json_sync._atomic_write_json", side_effect=OSError("simulated write failure")):
            with self.assertRaisesRegex(WhisperJsonEditError, "did not complete"):
                apply_whisper_json_edits_to_job(self.job)
        self.assertEqual((self.job / "whisper_transcript.json").read_bytes(), original_transcript)
        self.assertEqual((self.job / "smart_sync_plan.json").read_bytes(), original_plan)
        self.assertTrue((self.job / "story_context_checkpoint.json").is_file())


if __name__ == "__main__":
    unittest.main()
