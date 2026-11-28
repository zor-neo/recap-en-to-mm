from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
PUBLISHER = ROOT / "youtube_publisher"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
if str(PUBLISHER) not in sys.path:
    sys.path.insert(0, str(PUBLISHER))

from youtube_metadata import (  # noqa: E402
    BRAND_SUFFIX,
    build_description,
    map_chapters_to_timing,
    merge_reviewed_localizations,
    metadata_to_manifest,
    retarget_manifest,
    validate_chapters,
)
from manifest import ManifestValidationError, UploadManifest  # noqa: E402


class ChapterMappingTests(unittest.TestCase):
    def setUp(self):
        self.timing = [
            {"source_unit_id": None, "audio_start": 0.0, "audio_end": 4.0, "is_opening": True},
            {"source_unit_id": 11, "audio_start": 4.0, "audio_end": 18.0},
            {"source_unit_id": 27, "audio_start": 20.0, "audio_end": 38.0},
            {"source_unit_id": 42, "audio_start": 43.0, "audio_end": 58.0},
            {"source_unit_id": 59, "audio_start": 70.0, "audio_end": 88.0},
        ]
        self.draft = [
            {"start_id": 11, "title": "The First Shadow"},
            {"start_id": 27, "title": "Into the Unknown"},
            {"start_id": 42, "title": "Hidden Currents"},
            {"start_id": 59, "title": "Beyond the Silence"},
        ]

    def test_legacy_empty_localizations_do_not_override_fresh_or_reviewed_metadata(self):
        generated = {"localizations": {"en": {"title": "Generated", "description_body": "Generated copy."}}}
        self.assertEqual(
            merge_reviewed_localizations(generated, {"localizations": {}}),
            generated,
        )
        self.assertEqual(
            merge_reviewed_localizations(generated, {"localizations": {}, "localizations_reviewed": True}),
            {"localizations": {}},
        )
        edited = {"localizations": {"en": {"title": "Edited", "description_body": "Reviewed copy."}}}
        self.assertEqual(merge_reviewed_localizations(generated, edited), edited)

    def test_chapters_follow_final_speech_times_and_have_valid_spacing(self):
        chapters, events = map_chapters_to_timing(self.draft, self.timing)
        self.assertEqual(len(chapters), 4)
        self.assertEqual(chapters[0]["timestamp"], "00:00")
        self.assertEqual(chapters[0]["start_seconds"], 0.0)
        self.assertEqual(chapters[0]["overlay_start_seconds"], 4.0)
        self.assertEqual(chapters[1]["timestamp"], "00:20")
        self.assertEqual(chapters[2]["timestamp"], "00:43")
        self.assertEqual(events[0]["start_seconds"], 4.0)
        validate_chapters(chapters)

    def test_duplicate_chapter_titles_are_rejected(self):
        chapters = [
            {"start_seconds": 0.0, "title": "The Beginning"},
            {"start_seconds": 20.0, "title": "The First Shadow"},
            {"start_seconds": 40.0, "title": "The First Shadow"},
        ]
        with self.assertRaisesRegex(ValueError, "titles must be distinct"):
            validate_chapters(chapters)

    def test_long_output_tops_up_to_six_spaced_chapters_and_title_events(self):
        timing = [
            {"source_unit_id": uid, "audio_start": float((uid - 1) * 24),
             "audio_end": float((uid - 1) * 24 + 18)}
            for uid in range(1, 13)
        ]
        draft = [
            {"start_id": 1, "title": "The First Shadow"},
            {"start_id": 4, "title": "Hidden Currents"},
            {"start_id": 7, "title": "The Final Turn"},
            {"start_id": 10, "title": "Beyond the Silence"},
        ]
        chapters, events = map_chapters_to_timing(draft, timing)
        self.assertEqual(len(chapters), 6)
        self.assertEqual(len(events), 6)
        self.assertEqual(chapters[0]["timestamp"], "00:00")
        self.assertTrue(all(b["start_seconds"] - a["start_seconds"] >= 10
                            for a, b in zip(chapters, chapters[1:])))

    def test_user_edited_title_wins_and_timing_is_remapped(self):
        edited = [
            {"start_id": 11, "title": "The New Dawn"},
            {"start_id": 42, "title": "A Hidden Truth"},
            {"start_id": 59, "title": "The Last Light"},
        ]
        chapters, _ = map_chapters_to_timing(self.draft, self.timing, edited_chapters=edited)
        self.assertEqual([row["title"] for row in chapters], [row["title"] for row in edited])
        self.assertEqual([row["start_id"] for row in chapters], [11, 42, 59])

    def test_short_or_too_close_chapters_are_not_exported(self):
        short_timing = [
            {"source_unit_id": i, "audio_start": float(i), "audio_end": float(i + 4)}
            for i in range(1, 4)
        ]
        draft = [{"start_id": i, "title": f"Chapter {i}"} for i in range(1, 4)]
        chapters, events = map_chapters_to_timing(draft, short_timing)
        self.assertEqual(chapters, [])
        self.assertEqual(events, [])

    def test_manifest_is_reviewable_private_and_has_timestamp_chapters(self):
        chapters, _ = map_chapters_to_timing(self.draft, self.timing)
        metadata = {
            "title": "မထင်မှတ်သော ခရီး",
            "description_body": "ဖုံးကွယ်နေသော အမှန်တရားကို ရှာဖွေတွေ့ရှိရန် ဇာတ်လမ်းကို လိုက်ကြည့်ပါ။",
            "hashtags": ["#မြန်မာဇာတ်လမ်း", "#ရုပ်ရှင်ဇာတ်လမ်း", "#GMR"],
            "tags": ["ရုပ်ရှင်ဇာတ်လမ်း", "movie recap"],
            "chapters": chapters,
        }
        manifest = metadata_to_manifest(metadata, video_path=Path("film.mp4"), job_key="job-1")
        self.assertTrue(manifest["title"].endswith(BRAND_SUFFIX))
        self.assertIn("00:00 The First Shadow", manifest["description"])
        self.assertIn("00:20 Into the Unknown", manifest["description"])
        self.assertIn("#မြန်မာဇာတ်လမ်း #ရုပ်ရှင်ဇာတ်လမ်း #GMR", manifest["description"])
        self.assertEqual(manifest["privacy_status"], "private")
        self.assertFalse(manifest["rights_reviewed"])
        self.assertFalse(manifest["ai_disclosure_reviewed"])
        self.assertEqual(manifest["default_language"], "my")

    def test_english_localization_gets_gmr_suffix_chapter_links_and_api_serialization(self):
        chapters, _ = map_chapters_to_timing(self.draft, self.timing)
        metadata = {
            "title": "မထင်မှတ်သော ခရီး",
            "description_body": "ဖုံးကွယ်နေသော အမှန်တရားကို ရှာဖွေပါ။",
            "localizations": {"en": {
                "title": "An Unexpected Journey",
                "description_body": "An intriguing recap, narrated in Burmese, follows a hidden truth.",
            }},
            "chapters": chapters,
        }
        manifest = metadata_to_manifest(metadata, video_path=Path("film.mp4"), job_key="job-localized")
        self.assertEqual(manifest["default_language"], "my")
        english = manifest["localizations"]["en"]
        self.assertEqual(english["title"], f"An Unexpected Journey{BRAND_SUFFIX}")
        self.assertIn("Story chapters\n00:00 The First Shadow", english["description"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "film.mp4"
            video.write_bytes(b"test video")
            manifest["video_path"] = str(video)
            parsed = UploadManifest.from_mapping(manifest, base_dir=root, allowed_roots=[root])
            resource = parsed.to_youtube_resource()
            self.assertEqual(resource["snippet"]["defaultLanguage"], "my")
            self.assertEqual(resource["localizations"], manifest["localizations"])

    def test_multibyte_burmese_description_is_checked_by_api_byte_limit(self):
        with self.assertRaisesRegex(ValueError, "5000-byte UTF-8 limit"):
            metadata_to_manifest(
                {"title": "ဇာတ်လမ်းတစ်ပုဒ်", "description_body": "က" * 1700, "chapters": []},
                video_path=Path("film.mp4"), job_key="job-byte-limit",
            )

    def test_upload_manifest_enforces_byte_limit_for_default_and_localized_descriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "film.mp4"
            video.write_bytes(b"test video")
            base = {
                "idempotency_key": "job-byte-limit", "video_path": str(video),
                "title": f"ဇာတ်လမ်းတစ်ပုဒ်{BRAND_SUFFIX}", "description": "Valid Burmese description.",
                "category_id": "1", "privacy_status": "private", "notify_subscribers": False,
                "made_for_kids": None, "contains_synthetic_media": None,
                "rights_reviewed": False, "ai_disclosure_reviewed": False,
                "default_language": "my",
            }
            with self.subTest(field="description"), self.assertRaisesRegex(ManifestValidationError, "5000-byte"):
                UploadManifest.from_mapping(
                    {**base, "description": "က" * 1700}, base_dir=root, allowed_roots=[root],
                )
            with self.subTest(field="localized description"), self.assertRaisesRegex(ManifestValidationError, "5000-byte"):
                UploadManifest.from_mapping(
                    {**base, "localizations": {"en": {
                        "title": f"A Hidden Story{BRAND_SUFFIX}", "description": "က" * 1700,
                    }}}, base_dir=root, allowed_roots=[root],
                )

    def test_optional_caption_and_playlist_settings_survive_manifest_creation(self):
        metadata = {
            "title": "မထင်မှတ်သော ခရီး",
            "description_body": "ဖုံးကွယ်နေသော အမှန်တရားကို ရှာဖွေပါ။",
            "chapters": [],
            "review_fields": {
                "captions_path": "prepare/captions/recap.srt",
                "caption_language": "my",
                "caption_name": "မြန်မာစာတန်းထိုး",
                "playlist_id": "PL-example-123",
            },
        }
        manifest = metadata_to_manifest(metadata, video_path=Path("film.mp4"), job_key="job-optional-tools")
        self.assertEqual(manifest["captions_path"], "prepare/captions/recap.srt")
        self.assertEqual(manifest["caption_language"], "my")
        self.assertEqual(manifest["caption_name"], "မြန်မာစာတန်းထိုး")
        self.assertEqual(manifest["playlist_id"], "PL-example-123")

    def test_existing_publisher_accepts_manifest_but_blocks_unreviewed_upload(self):
        chapters, _ = map_chapters_to_timing(self.draft, self.timing)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "film.mp4"
            video.write_bytes(b"test video")
            raw = metadata_to_manifest({
                "title": "မထင်မှတ်သော ခရီး",
                "description_body": "ဖုံးကွယ်နေသော အမှန်တရားကို ရှာဖွေပါ။",
                "tags": ["movie recap"], "chapters": chapters,
            }, video_path=video, job_key="job-1")
            parsed = UploadManifest.from_mapping(raw, base_dir=root, allowed_roots=[root])
            self.assertEqual(parsed.video_path, video.resolve())
            self.assertGreaterEqual(len(parsed.upload_blockers), 4)

    def test_metadata_without_chapters_is_valid_for_short_output(self):
        manifest = metadata_to_manifest(
            {"title": "ဇာတ်လမ်းတစ်ပုဒ်", "description_body": "မြန်မာဘာသာဖြင့် ဇာတ်လမ်းအနှစ်ချုပ်။", "chapters": []},
            video_path=Path("short.mp4"), job_key="short-job",
        )
        self.assertNotIn("အချိန်အလိုက် ဇာတ်လမ်းအပိုင်းများ", manifest["description"])

    def test_english_only_upload_copy_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Burmese text"):
            metadata_to_manifest(
                {"title": "The Lost Story", "description_body": "An intriguing story."},
                video_path=Path("film.mp4"), job_key="job-1",
            )

    def test_official_movie_name_is_rejected_from_public_copy(self):
        with self.assertRaisesRegex(ValueError, "Official movie name.*Flight Plan"):
            metadata_to_manifest(
                {
                    "title": "Flight Plan ကို မယုံနိုင်စရာလှည့်ကွက်",
                    "description_body": "Flight Plan ထဲက အဖြစ်အပျက်ကို လိုက်ကြည့်ပါ။",
                    "hashtags": ["#FlightPlan", "#မြန်မာဇာတ်လမ်း", "#GMR"],
                    "excluded_movie_titles": ["Flight Plan"],
                },
                video_path=Path("film.mp4"), job_key="job-1",
            )

    def test_official_movie_name_is_rejected_from_compact_hashtag(self):
        with self.assertRaisesRegex(ValueError, "Official movie name"):
            metadata_to_manifest(
                {
                    "title": "မထင်မှတ်သော နောက်ဆုံးလှည့်ကွက်",
                    "description_body": "အမှန်တရားကို သိရှိရန် ဇာတ်လမ်းကို လိုက်ကြည့်ပါ။",
                    "hashtags": ["#FlightPlan", "#မြန်မာဇာတ်လမ်း"],
                    "excluded_movie_titles": ["Flight Plan"],
                },
                video_path=Path("film.mp4"), job_key="job-2",
            )

    def test_retarget_manifest_updates_video_and_captions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps({"video_path": "old", "captions_path": "old.srt"}), encoding="utf-8")
            video = root / "new.mp4"
            captions = root / "new.srt"
            retarget_manifest(manifest_path, video, captions)
            saved = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["video_path"], str(video.resolve()))
            self.assertEqual(saved["captions_path"], str(captions.resolve()))


if __name__ == "__main__":
    unittest.main()
