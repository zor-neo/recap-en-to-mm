from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from translation_sync import TranslationSyncError, build_translation_sync, write_synced_plan


def fixture():
    plan = {
        "planner_mode": "planner-v1",
        "segmentation_profile": "sentence-lines",
        "translation_direction": "en_to_mm",
        "original_movie_title": "Example Film",
        "segments": [
            {"atomic_id": 10, "source_text": "The hero arrives.", "narration": "သူရဲကောင်း ရောက်လာတယ်။",
             "translation": "သူရဲကောင်း ရောက်လာတယ်။", "video_start": 0.0, "video_end": 2.0},
            {"atomic_id": 20, "source_text": "She sees the letter.", "narration": "သူမ စာကို မြင်တယ်။",
             "translation": "သူမ စာကို မြင်တယ်။", "video_start": 2.0, "video_end": 4.0},
        ],
    }
    checkpoint = {
        "planner_mode": "planner-v1",
        "segmentation_profile": "sentence-lines",
        "translation_direction": "en_to_mm",
        "source_fingerprint": "source-v1",
        "items": [
            {"id": 10, "source_text": "The hero arrives.", "translation": "သူရဲကောင်း အလျင်အမြန် ရောက်လာတယ်။"},
            {"id": 20, "source_text": "She sees the letter.", "translation": "သူမ စာကို မြင်တယ်။"},
            {"id": 99, "source_text": "Obsolete unit.", "translation": "ဟောင်းနေတဲ့စာကြောင်း။"},
        ],
    }
    return plan, checkpoint


class TranslationSyncTests(unittest.TestCase):
    def test_only_changed_ids_update_plan_narration_and_translation(self):
        plan, checkpoint = fixture()
        updated, changes, extras = build_translation_sync(
            plan, checkpoint, expected_source_fingerprint="source-v1",
        )
        self.assertEqual([(x.segment_index, x.atomic_id) for x in changes], [(1, 10)])
        self.assertEqual(updated["segments"][0]["narration"], checkpoint["items"][0]["translation"])
        self.assertEqual(updated["segments"][0]["translation"], checkpoint["items"][0]["translation"])
        self.assertEqual(updated["segments"][1], plan["segments"][1])
        self.assertEqual(updated["original_movie_title"], plan["original_movie_title"])
        self.assertEqual(plan["segments"][0]["narration"], "သူရဲကောင်း ရောက်လာတယ်။")
        self.assertEqual(extras, [99])

    def test_whitespace_only_difference_is_a_noop(self):
        plan, checkpoint = fixture()
        checkpoint["items"][0]["translation"] = "  သူရဲကောင်း\nရောက်လာတယ်။  "
        updated, changes, _extras = build_translation_sync(plan, checkpoint)
        self.assertEqual(changes, [])
        self.assertEqual(updated["segments"], plan["segments"])

    def test_missing_active_id_is_rejected_without_partial_update(self):
        plan, checkpoint = fixture()
        checkpoint["items"] = checkpoint["items"][:1]
        with self.assertRaisesRegex(TranslationSyncError, "missing 1 active plan ID"):
            build_translation_sync(plan, checkpoint)
        self.assertEqual(plan["segments"][0]["narration"], "သူရဲကောင်း ရောက်လာတယ်။")

    def test_duplicate_translation_id_is_rejected(self):
        plan, checkpoint = fixture()
        checkpoint["items"].append(dict(checkpoint["items"][0]))
        with self.assertRaisesRegex(TranslationSyncError, "duplicate ID 10"):
            build_translation_sync(plan, checkpoint)

    def test_empty_translation_is_rejected(self):
        plan, checkpoint = fixture()
        checkpoint["items"][0]["translation"] = "  "
        with self.assertRaisesRegex(TranslationSyncError, "ID 10 is empty"):
            build_translation_sync(plan, checkpoint)

    def test_mismatched_source_text_or_job_fingerprint_is_rejected(self):
        plan, checkpoint = fixture()
        checkpoint["items"][0]["source_text"] = "Different source line."
        with self.assertRaisesRegex(TranslationSyncError, "Source text does not match"):
            build_translation_sync(plan, checkpoint)
        updated, changes, _extras = build_translation_sync(
            plan, checkpoint, expected_source_fingerprint="source-v1",
        )
        self.assertTrue(changes)
        self.assertEqual(updated["segments"][0]["source_text"], "The hero arrives.")
        self.assertEqual(updated["segments"][0]["narration"], checkpoint["items"][0]["translation"])
        plan, checkpoint = fixture()
        with self.assertRaisesRegex(TranslationSyncError, "different source revision/job"):
            build_translation_sync(plan, checkpoint, expected_source_fingerprint="other-source")

    def test_incompatible_metadata_is_rejected(self):
        plan, checkpoint = fixture()
        checkpoint["segmentation_profile"] = "older-profile"
        with self.assertRaisesRegex(TranslationSyncError, "segmentation_profile"):
            build_translation_sync(plan, checkpoint)

    def test_write_creates_backup_and_replaces_plan(self):
        plan, checkpoint = fixture()
        updated, changes, _extras = build_translation_sync(plan, checkpoint)
        self.assertTrue(changes)
        with tempfile.TemporaryDirectory() as temp:
            plan_path = Path(temp) / "smart_sync_plan.json"
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            backup = write_synced_plan(plan_path, updated)
            saved = json.loads(plan_path.read_text(encoding="utf-8"))
            old = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(saved["segments"][0]["narration"], checkpoint["items"][0]["translation"])
            self.assertEqual(old["segments"][0]["narration"], plan["segments"][0]["narration"])
            self.assertTrue(backup.is_file())


if __name__ == "__main__":
    unittest.main()
