from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from unittest.mock import patch

from youtube_publisher.ledger import UploadLedger
from youtube_publisher.manifest import UploadManifest
from youtube_publisher.service import YouTubePublisher


class UploadGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.jobs = self.root / "jobs"
        self.jobs.mkdir()
        self.video = self.jobs / "final.mp4"
        self.video.write_bytes(b"synthetic test media")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def manifest(self, *, privacy: str = "private", publish_at: str | None = None) -> UploadManifest:
        return UploadManifest.from_mapping(
            {
                "idempotency_key": "job-gate-test",
                "video_path": str(self.video),
                "title": "Reviewed title",
                "description": "Reviewed description",
                "category_id": "1",
                "privacy_status": privacy,
                "publish_at": publish_at,
                "notify_subscribers": False,
                "made_for_kids": False,
                "contains_synthetic_media": False,
                "rights_reviewed": True,
                "ai_disclosure_reviewed": True,
            },
            base_dir=self.root,
            allowed_roots=[self.jobs],
        )

    def test_confirmation_or_explicit_private_auto_mode_is_required(self) -> None:
        publisher = YouTubePublisher()
        manifest = self.manifest()
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(PermissionError, "No upload was made"):
                publisher._check_upload_gates(manifest, confirm_upload=False)
            publisher._check_upload_gates(manifest, confirm_upload=True)
            with patch.dict(os.environ, {"YOUTUBE_AUTO_UPLOAD_ENABLED": "true"}, clear=True):
                publisher._check_upload_gates(manifest, confirm_upload=False)

    def test_public_upload_requires_separate_opt_in(self) -> None:
        publisher = YouTubePublisher()
        with patch.dict(os.environ, {"YOUTUBE_AUTO_UPLOAD_ENABLED": "true"}, clear=True):
            with self.assertRaisesRegex(PermissionError, "Public uploads are disabled"):
                publisher._check_upload_gates(self.manifest(privacy="public"), confirm_upload=False)
            with patch.dict(
                os.environ,
                {"YOUTUBE_AUTO_UPLOAD_ENABLED": "true", "YOUTUBE_ALLOW_PUBLIC_UPLOADS": "true"},
                clear=True,
            ):
                publisher._check_upload_gates(self.manifest(privacy="public"), confirm_upload=False)

    def test_scheduled_publication_requires_separate_opt_in(self) -> None:
        publisher = YouTubePublisher()
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        manifest = self.manifest(publish_at=future)
        with patch.dict(os.environ, {"YOUTUBE_AUTO_UPLOAD_ENABLED": "true"}, clear=True):
            with self.assertRaisesRegex(PermissionError, "Scheduled public release is disabled"):
                publisher._check_upload_gates(manifest, confirm_upload=False)
            with patch.dict(
                os.environ,
                {"YOUTUBE_AUTO_UPLOAD_ENABLED": "true", "YOUTUBE_ALLOW_SCHEDULED_PUBLICATION": "true"},
                clear=True,
            ):
                publisher._check_upload_gates(manifest, confirm_upload=False)

    def test_unreviewed_rights_and_disclosure_block_even_with_confirmation(self) -> None:
        publisher = YouTubePublisher()
        data = {
            "idempotency_key": "job-unreviewed",
            "video_path": str(self.video),
            "title": "Draft",
            "description": "",
            "category_id": "1",
            "privacy_status": "private",
            "notify_subscribers": False,
            "made_for_kids": None,
            "contains_synthetic_media": None,
            "rights_reviewed": False,
            "ai_disclosure_reviewed": False,
        }
        manifest = UploadManifest.from_mapping(data, base_dir=self.root, allowed_roots=[self.jobs])
        with self.assertRaisesRegex(PermissionError, "review checklist"):
            publisher._check_upload_gates(manifest, confirm_upload=True)


class CaptionRetryTests(unittest.TestCase):
    class Request:
        def __init__(self, callback):
            self.callback = callback

        def next_chunk(self, **_kwargs):
            return None, self.callback()

        def execute(self):
            return self.callback()

    class FakeAPI:
        def __init__(self, *, fail_caption_inserts=0, accept_then_raise=False, fail_video_updates=False):
            self.video_insert_calls = 0
            self.video_list_calls = 0
            self.video_update_calls = 0
            self.caption_insert_calls = 0
            self.caption_list_calls = 0
            self.fail_caption_inserts = fail_caption_inserts
            self.accept_then_raise = accept_then_raise
            self.fail_video_updates = fail_video_updates
            self.video_body = None
            self.video_update_body = None
            self.video_snippet = {
                "title": "Reviewed title", "description": "Reviewed description",
                "categoryId": "1", "tags": ["existing-tag"], "defaultLanguage": "my",
            }
            self.caption_body = None
            self.tracks = []

        def videos(self):
            return self

        def captions(self):
            return self

        def insert(self, **kwargs):
            if "notifySubscribers" in kwargs:
                self.video_insert_calls += 1
                self.video_body = kwargs["body"]
                return CaptionRetryTests.Request(lambda: {"id": "video-123"})
            self.caption_insert_calls += 1
            self.caption_body = kwargs["body"]

            def complete_caption():
                if self.caption_insert_calls <= self.fail_caption_inserts:
                    if self.accept_then_raise:
                        self.tracks.append({
                            "id": "caption-456", "snippet": dict(self.caption_body["snippet"]),
                        })
                    raise RuntimeError("synthetic caption insert failure")
                track = {"id": "caption-456", "snippet": dict(self.caption_body["snippet"])}
                self.tracks.append(track)
                return {"id": track["id"]}

            return CaptionRetryTests.Request(complete_caption)

        def list(self, **kwargs):
            if "id" in kwargs:
                self.video_list_calls += 1
                return CaptionRetryTests.Request(lambda: {
                    "items": [{"id": kwargs["id"], "snippet": dict(self.video_snippet)}],
                })
            self.caption_list_calls += 1
            return CaptionRetryTests.Request(lambda: {"items": list(self.tracks)})

        def update(self, **kwargs):
            self.video_update_calls += 1
            self.video_update_body = kwargs["body"]

            def complete_update():
                if self.fail_video_updates:
                    raise RuntimeError("synthetic video snippet update failure")
                self.video_snippet = dict(self.video_update_body["snippet"])
                return {"id": self.video_update_body["id"], "snippet": dict(self.video_snippet)}

            return CaptionRetryTests.Request(complete_update)

    class FakeMediaFileUpload:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.jobs = self.root / "jobs"
        self.jobs.mkdir()
        self.video = self.jobs / "final.mp4"
        self.video.write_bytes(b"synthetic test media")
        self.caption = self.jobs / "SRT_for_upload" / f"{self.video.stem}.srt"
        self.caption.parent.mkdir()
        self.caption.write_text("1\n00:00:04,000 --> 00:00:06,000\nမင်္ဂလာပါ\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def manifest(self):
        return UploadManifest.from_mapping({
            "idempotency_key": "job-caption-test",
            "video_path": str(self.video),
            "captions_path": str(self.caption),
            "caption_language": "my",
            "caption_name": "Burmese captions",
            "title": "Reviewed title",
            "description": "Reviewed description",
            "category_id": "1",
            "privacy_status": "private",
            "notify_subscribers": False,
            "made_for_kids": False,
            "contains_synthetic_media": False,
            "rights_reviewed": True,
            "ai_disclosure_reviewed": True,
        }, base_dir=self.root, allowed_roots=[self.jobs])

    def run_upload(self, api, manifest, publisher):
        package = types.ModuleType("googleapiclient")
        package.__path__ = []
        http = types.ModuleType("googleapiclient.http")
        http.MediaFileUpload = self.FakeMediaFileUpload
        with mock.patch.dict(sys.modules, {"googleapiclient": package, "googleapiclient.http": http}), \
             mock.patch.dict(os.environ, {"YOUTUBE_ALLOWED_ROOTS": str(self.jobs)}, clear=True), \
             mock.patch.object(publisher, "_get_service", return_value=api):
            return publisher.upload_video(manifest, confirm_upload=True)

    def test_successful_video_push_attaches_burmese_srt_and_repeat_is_idempotent(self):
        api = self.FakeAPI()
        publisher = YouTubePublisher()
        publisher.ledger = UploadLedger(self.root / "ledger.json")
        manifest = self.manifest()
        first = self.run_upload(api, manifest, publisher)
        second = self.run_upload(api, manifest, publisher)
        self.assertEqual(first["caption_status"], "uploaded")
        self.assertEqual(first["caption_language"], "my")
        self.assertEqual(first["spoken_audio_language_status"], "updated")
        self.assertEqual(first["spoken_audio_language"], "my")
        self.assertEqual(second["caption_status"], "already_uploaded")
        self.assertEqual(second["spoken_audio_language_status"], "already_set")
        self.assertTrue(second["already_uploaded"])
        self.assertEqual(api.video_insert_calls, 1)
        self.assertEqual(api.video_update_calls, 1)
        self.assertEqual(api.caption_insert_calls, 1)
        self.assertEqual(api.caption_body["snippet"]["language"], "my")
        self.assertNotIn("defaultAudioLanguage", api.video_body["snippet"])
        self.assertEqual(api.video_update_body["snippet"]["defaultAudioLanguage"], "my")
        self.assertEqual(api.video_update_body["snippet"]["tags"], ["existing-tag"])

    def test_retry_repairs_spoken_audio_language_without_resending_completed_video(self):
        api = self.FakeAPI()
        publisher = YouTubePublisher()
        publisher.ledger = UploadLedger(self.root / "ledger.json")
        manifest = self.manifest()
        self.run_upload(api, manifest, publisher)
        api.video_snippet.pop("defaultAudioLanguage")
        result = self.run_upload(api, manifest, publisher)
        self.assertTrue(result["already_uploaded"])
        self.assertEqual(result["spoken_audio_language_status"], "updated")
        self.assertEqual(result["caption_status"], "already_uploaded")
        self.assertEqual(api.video_insert_calls, 1)
        self.assertEqual(api.video_update_calls, 2)

    def test_spoken_audio_language_update_failure_is_reported_and_retried_without_video_resend(self):
        api = self.FakeAPI(fail_video_updates=True)
        publisher = YouTubePublisher()
        publisher.ledger = UploadLedger(self.root / "ledger.json")
        manifest = self.manifest()
        first = self.run_upload(api, manifest, publisher)
        self.assertEqual(first["spoken_audio_language_status"], "retryable")
        self.assertEqual(first["caption_status"], "uploaded")
        api.fail_video_updates = False
        second = self.run_upload(api, manifest, publisher)
        self.assertTrue(second["already_uploaded"])
        self.assertEqual(second["spoken_audio_language_status"], "updated")
        self.assertEqual(api.video_insert_calls, 1)
        self.assertEqual(api.caption_insert_calls, 1)

    def test_caption_failure_retries_only_the_caption_after_video_completion(self):
        api = self.FakeAPI(fail_caption_inserts=1)
        publisher = YouTubePublisher()
        publisher.ledger = UploadLedger(self.root / "ledger.json")
        manifest = self.manifest()
        first = self.run_upload(api, manifest, publisher)
        second = self.run_upload(api, manifest, publisher)
        self.assertEqual(first["caption_status"], "retryable")
        self.assertEqual(second["caption_status"], "uploaded")
        self.assertTrue(second["already_uploaded"])
        self.assertEqual(api.video_insert_calls, 1, "caption retry must never insert a duplicate video")
        self.assertEqual(api.caption_insert_calls, 2)
        record = publisher.ledger.get(manifest.idempotency_key)
        self.assertEqual(record["status"], "complete")
        self.assertEqual(record["caption_stage"]["status"], "complete")

    def test_ambiguous_caption_success_is_reconciled_without_a_duplicate_track(self):
        api = self.FakeAPI(fail_caption_inserts=1, accept_then_raise=True)
        publisher = YouTubePublisher()
        publisher.ledger = UploadLedger(self.root / "ledger.json")
        result = self.run_upload(api, self.manifest(), publisher)
        self.assertEqual(result["caption_status"], "already_uploaded")
        self.assertEqual(api.video_insert_calls, 1)
        self.assertEqual(api.caption_insert_calls, 1)
        self.assertEqual(len(api.tracks), 1)


if __name__ == "__main__":
    unittest.main()
