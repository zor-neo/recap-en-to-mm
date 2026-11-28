from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from youtube_publisher.manifest import ManifestValidationError, UploadManifest


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.jobs = self.root / "jobs"
        self.jobs.mkdir()
        self.video = self.jobs / "final.mp4"
        self.video.write_bytes(b"synthetic test media")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_data(self) -> dict[str, object]:
        return {
            "idempotency_key": "job-001",
            "video_path": str(self.video),
            "title": "A Burmese recap",
            "description": "A factual description.",
            "tags": ["recap", "Burmese"],
            "category_id": "1",
            "default_language": "my",
            "localizations": {"en": {"title": "A recap", "description": "English description."}},
            "privacy_status": "private",
            "notify_subscribers": False,
            "made_for_kids": False,
            "contains_synthetic_media": False,
            "rights_reviewed": True,
            "ai_disclosure_reviewed": True,
        }

    def load(self, data: dict[str, object] | None = None) -> UploadManifest:
        return UploadManifest.from_mapping(
            data or self.make_data(), base_dir=self.root, allowed_roots=[self.jobs]
        )

    def test_serializes_explicit_privacy_and_burmese_metadata(self) -> None:
        manifest = self.load()
        resource = manifest.to_youtube_resource()
        self.assertEqual(resource["snippet"]["defaultLanguage"], "my")
        self.assertNotIn("defaultAudioLanguage", resource["snippet"])
        preview = manifest.preview()
        self.assertEqual(preview["spoken_audio_language"], "my")
        self.assertIn("videos.update", preview["spoken_audio_language_note"])
        self.assertEqual(resource["localizations"]["en"]["title"], "A recap")
        self.assertEqual(resource["status"]["privacyStatus"], "private")
        self.assertIs(resource["status"]["selfDeclaredMadeForKids"], False)
        self.assertIs(resource["status"]["containsSyntheticMedia"], False)
        self.assertEqual(manifest.upload_blockers, [])

    def test_timed_caption_manifest_previews_burmese_track_and_api_language_limit(self) -> None:
        caption = self.jobs / "SRT_for_upload" / f"{self.video.stem}.srt"
        caption.parent.mkdir()
        caption.write_text("1\n00:00:04,000 --> 00:00:06,000\nမင်္ဂလာပါ\n", encoding="utf-8")
        data = self.make_data()
        data.update({
            "captions_path": str(caption),
            "caption_language": "my",
            "caption_name": "Burmese captions",
        })
        manifest = self.load(data)
        preview = manifest.preview()
        self.assertEqual(preview["captions_path"], str(caption.resolve()))
        self.assertEqual(preview["caption_language"], "my")
        self.assertEqual(preview["caption_upload"], "automatic_after_video_insert")
        self.assertIn("preserving", preview["spoken_audio_language_note"])

    def test_burmese_manifest_replaces_a_stale_caption_path_with_the_video_paired_srt(self) -> None:
        canonical = self.jobs / "SRT_for_upload" / f"{self.video.stem}.srt"
        canonical.parent.mkdir()
        canonical.write_text("1\n00:00:04,000 --> 00:00:06,000\nမှန်ကန်\n", encoding="utf-8")
        stale = self.jobs / "old.srt"
        stale.write_text("1\n00:00:00,000 --> 00:00:01,000\nအဟောင်း\n", encoding="utf-8")
        data = self.make_data()
        data["captions_path"] = str(stale)
        manifest = self.load(data)
        self.assertEqual(manifest.preview()["captions_path"], str(canonical.resolve()))

    def test_burmese_manifest_rejects_a_stale_caption_path_if_canonical_srt_is_missing(self) -> None:
        stale = self.jobs / "old.srt"
        stale.write_text("1\n00:00:00,000 --> 00:00:01,000\nအဟောင်း\n", encoding="utf-8")
        data = self.make_data()
        data["captions_path"] = str(stale)
        with self.assertRaisesRegex(ManifestValidationError, "canonical file is missing"):
            self.load(data)

    def test_burmese_manifest_auto_attaches_canonical_srt_when_legacy_manifest_omits_path(self) -> None:
        canonical = self.jobs / "SRT_for_upload" / f"{self.video.stem}.srt"
        canonical.parent.mkdir()
        canonical.write_text("1\n00:00:04,000 --> 00:00:06,000\nမှန်ကန်\n", encoding="utf-8")
        manifest = self.load()
        self.assertEqual(manifest.preview()["captions_path"], str(canonical.resolve()))

    def test_review_gates_block_upload_without_guessing(self) -> None:
        data = self.make_data()
        data["made_for_kids"] = None
        data["contains_synthetic_media"] = None
        data["rights_reviewed"] = False
        data["ai_disclosure_reviewed"] = False
        manifest = self.load(data)
        self.assertEqual(len(manifest.upload_blockers), 4)

    def test_media_outside_allowed_roots_is_rejected(self) -> None:
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"not allowed")
        data = self.make_data()
        data["video_path"] = str(outside)
        with self.assertRaises(ManifestValidationError):
            self.load(data)

    def test_title_limit_is_enforced(self) -> None:
        data = self.make_data()
        data["title"] = "x" * 101
        with self.assertRaisesRegex(ManifestValidationError, "100-character"):
            self.load(data)

    def test_scheduled_release_requires_private_status_and_timezone(self) -> None:
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        data = self.make_data()
        data["publish_at"] = future
        self.assertEqual(self.load(data).publish_at, future)
        data["privacy_status"] = "public"
        with self.assertRaisesRegex(ManifestValidationError, "requires privacy_status='private'"):
            self.load(data)

    def test_scheduled_release_must_have_timezone(self) -> None:
        data = self.make_data()
        data["publish_at"] = "2030-01-01T12:00:00"
        with self.assertRaisesRegex(ManifestValidationError, "include a timezone"):
            self.load(data)

    def test_privacy_is_required_and_explicit(self) -> None:
        data = self.make_data()
        del data["privacy_status"]
        with self.assertRaisesRegex(ManifestValidationError, "privacy_status"):
            self.load(data)

    def test_request_fingerprint_changes_when_metadata_changes(self) -> None:
        first = self.load()
        changed = self.make_data()
        changed["title"] = "Different title"
        second = self.load(changed)
        self.assertNotEqual(first.request_fingerprint(), second.request_fingerprint())


if __name__ == "__main__":
    unittest.main()
