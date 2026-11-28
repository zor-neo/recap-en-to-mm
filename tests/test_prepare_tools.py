from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import thumbnail_tools  # noqa: E402
import youtube_publisher.mcp_client as publisher_mcp_client  # noqa: E402
from youtube_publisher.mcp_client import call_tool  # noqa: E402
from prepare_tab import (  # noqa: E402
    PrepareTab,
    expand_saved_chapters_for_render,
    fallback_metadata_detected,
    has_timed_srt,
    legacy_official_title_candidates,
    strip_legacy_movie_title_disclosures,
)


class PrepareMigrationTests(unittest.TestCase):
    def test_fallback_presence_is_detected_even_after_prior_acknowledgment(self):
        fallback = {"generation_status": "fallback_review_required"}
        self.assertTrue(fallback_metadata_detected(fallback, {}))
        acknowledged = {**fallback, "fallback_review_acknowledged": True}
        self.assertTrue(fallback_metadata_detected(acknowledged, {}))

    def test_legacy_generic_fallback_copy_is_detected_even_without_status(self):
        from youtube_metadata import GENERIC_FALLBACK_DESCRIPTION, GENERIC_FALLBACK_TITLE
        legacy = {"title": GENERIC_FALLBACK_TITLE, "description_body": GENERIC_FALLBACK_DESCRIPTION}
        self.assertTrue(fallback_metadata_detected(legacy, {}))

    def test_platform_title_is_not_banned_but_legacy_official_title_is_recovered(self):
        metadata = {"excluded_movie_titles": []}
        draft = {"metadata": {
            "title": "လေယာဉ်ပေါ်က လျှို့ဝှက်ဆန်းကြယ်မှု ｜ Flight Plan",
            "tags": ["Flight Plan", "Mystery", "Thriller"],
        }}
        plan = {
            "original_movie_title": "Curious Case Of A Missing Child On A Plane Movie Story Recapped",
            "story_context": {
                "terms": ["Flight Plan", "mystery", "one-armed bear"],
                "name_consistency": ["Flight Plan", "Kyle Pratt"],
            },
        }
        self.assertEqual(legacy_official_title_candidates(metadata, draft, plan), ["Flight Plan"])

    def test_legacy_public_original_title_disclosure_line_is_removed_only(self):
        description = (
            "မြန်မာဘာသာဖြင့် ဇာတ်လမ်းကို ခံစားကြည့်ရှုပါ။\n\n"
            "မူရင်းရုပ်ရှင်အမည်: Curious Case Of A Missing Child On A Plane\n\n"
            "နောက်ကွယ်က အမှန်တရားကို ရှာဖွေလိုက်ပါ။"
        )
        cleaned, removed = strip_legacy_movie_title_disclosures(description)
        self.assertEqual(removed, 1)
        self.assertNotIn("Curious Case", cleaned)
        self.assertIn("နောက်ကွယ်က အမှန်တရား", cleaned)

    def test_old_completed_job_chapters_expand_from_final_audio_timing(self):
        metadata = {"chapters": [
            {"start_id": 1, "title": "The First Shadow"},
            {"start_id": 4, "title": "Hidden Currents"},
            {"start_id": 7, "title": "The Final Turn"},
            {"start_id": 10, "title": "Beyond the Silence"},
        ]}
        timing = [
            {"source_unit_id": uid, "audio_start": float((uid - 1) * 24),
             "audio_end": float((uid - 1) * 24 + 18)}
            for uid in range(1, 13)
        ]
        self.assertTrue(expand_saved_chapters_for_render(metadata, {"tts_timing_segments": timing}))
        self.assertEqual(len(metadata["chapters"]), 6)
        self.assertEqual(metadata["chapters"][0]["title"], "The First Shadow")
        self.assertTrue(all(b["start_seconds"] - a["start_seconds"] >= 10
                            for a, b in zip(metadata["chapters"], metadata["chapters"][1:])))

    def test_final_video_timed_srt_is_auto_discovered_as_the_only_allowed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            video = job / "edge_tts_smart_sync" / "final_edge_tts_smart_sync.mp4"
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            srt = video.parent / "SRT_for_upload" / f"{video.stem}.srt"
            srt.parent.mkdir()
            srt.write_text("1\n00:00:04,000 --> 00:00:06,000\nမင်္ဂလာပါ\n", encoding="utf-8")
            stale = job / "old.srt"
            stale.write_text("1\n00:00:00,000 --> 00:00:01,000\nအဟောင်း\n", encoding="utf-8")
            tab = object.__new__(PrepareTab)
            result = PrepareTab._discover_caption_path(
                tab, job, {"final_video_path": str(video)}, {"captions_path": str(stale)},
            )
        self.assertEqual(result, str(srt.resolve()))
        self.assertTrue(has_timed_srt("1\n00:00:04,000 --> 00:00:06,000\nမင်္ဂလာပါ\n"))
        self.assertFalse(has_timed_srt("မင်္ဂလာပါ\nNo timestamps"))

    def test_saved_stale_srt_is_not_used_when_canonical_final_srt_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            video = job / "edge_tts_smart_sync" / "final_edge_tts_smart_sync.mp4"
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            stale = job / "old.srt"
            stale.write_text("1\n00:00:00,000 --> 00:00:01,000\nအဟောင်း\n", encoding="utf-8")
            tab = object.__new__(PrepareTab)
            result = PrepareTab._discover_caption_path(
                tab, job, {"final_video_path": str(video)}, {"captions_path": str(stale)},
            )
        self.assertEqual(result, "")


class PrepareThumbnailFlowTests(unittest.TestCase):
    class Var:
        def __init__(self, value=""):
            self.value = value

        def get(self):
            return self.value

    def make_tab(self):
        tab = object.__new__(PrepareTab)
        tab._task_busy = False
        tab.thumbnail_path_var = self.Var("")
        tab.selected_candidate = object()
        return tab

    def test_preview_generates_thumbnail_from_selected_candidate_automatically(self):
        tab = self.make_tab()
        with mock.patch.object(PrepareTab, "_generate_thumbnail") as generate:
            PrepareTab._preview_mcp(tab)
        generate.assert_called_once()
        self.assertEqual(generate.call_args.kwargs["on_ready"].__self__, tab)
        self.assertEqual(generate.call_args.kwargs["on_ready"].__name__, "_preview_mcp")

    def test_upload_generates_thumbnail_before_preview_and_confirmation_flow(self):
        tab = self.make_tab()
        with mock.patch.object(PrepareTab, "_generate_thumbnail") as generate:
            PrepareTab._upload_mcp(tab)
        generate.assert_called_once()
        self.assertEqual(generate.call_args.kwargs["on_ready"].__self__, tab)
        self.assertEqual(generate.call_args.kwargs["on_ready"].__name__, "_upload_mcp")

    def test_hook_text_edit_schedules_live_thumbnail_refresh(self):
        tab = self.make_tab()
        tab._live_preview_enabled = True
        tab._live_preview_after_id = None
        tab.metadata = {"thumbnail_source": "generated_from_original_frame"}
        tab.hook_var = self.Var("လျှို့ဝှက်အမှန်တရား")
        tab.after = mock.Mock(return_value="after-id")
        PrepareTab._on_thumbnail_hook_changed(tab)
        tab.after.assert_called_once()
        self.assertEqual(tab.after.call_args.args[0], 500)
        self.assertEqual(tab.after.call_args.args[1].__self__, tab)
        self.assertEqual(tab.after.call_args.args[1].__name__, "_render_live_thumbnail_preview")


class ThumbnailToolTests(unittest.TestCase):
    def test_center_zoom_is_130_percent_and_keeps_native_frame_dimensions(self):
        class Frame:
            shape = (130, 260, 3)

            def __getitem__(self, region):
                return region

        cv2 = mock.Mock()
        cv2.INTER_CUBIC = 7
        cv2.resize.side_effect = lambda crop, size, interpolation: (crop, size, interpolation)
        crop, size, interpolation = thumbnail_tools._center_zoom_frame(cv2, Frame())
        self.assertEqual(crop, (slice(15, 115), slice(30, 230)))
        self.assertEqual(size, (260, 130))
        self.assertEqual(interpolation, cv2.INTER_CUBIC)

    def test_burmese_thumbnail_headline_uses_libass_and_preserves_unicode(self):
        ass = thumbnail_tools.build_thumbnail_ass("ဖုံးကွယ်ထားသော ခရီး", "Myanmar Text")
        self.assertIn("Fontname, Fontsize", ass)
        self.assertIn("Style: Thumbnail,Myanmar Text,", ass)
        self.assertIn("ဖုံးကွယ်ထားသော", ass)
        self.assertIn("ခရီး", ass)
        self.assertIn(r"\pos(640,578)", ass)

    def test_thumbnail_headline_is_burned_with_the_existing_ass_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base.png"
            output = root / "thumb.jpg"
            base.write_bytes(b"test base")

            def fake_ffmpeg(command, **kwargs):
                Path(command[-1]).write_bytes(b"rendered jpg")
                return mock.Mock(returncode=0, stderr="")

            with mock.patch.object(thumbnail_tools.subprocess, "run", side_effect=fake_ffmpeg) as run:
                result = thumbnail_tools.render_thumbnail_headline(
                    "ffmpeg", base, output, "လျှို့ဝှက်အမှန်တရား",
                )
            self.assertEqual(result, output)
            self.assertTrue(output.is_file())
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("-vf") + 1], "ass=thumbnail_headline.ass")
            self.assertEqual(command[command.index("-frames:v") + 1], "1")

    def test_prepare_page_canvas_keeps_wide_content_scrollable(self):
        from types import SimpleNamespace

        tab = object.__new__(PrepareTab)
        tab._page_canvas = mock.Mock()
        tab._page_content = mock.Mock()
        tab._page_window = 7
        tab._page_content.winfo_reqwidth.return_value = 1700
        tab._page_canvas.bbox.return_value = (0, 0, 1700, 1200)
        PrepareTab._on_page_canvas_configure(tab, SimpleNamespace(width=1300))
        tab._page_canvas.itemconfigure.assert_called_once_with(7, width=1700)
        tab._page_canvas.configure.assert_called_once_with(scrollregion=(0, 0, 1700, 1200))

    def test_quality_score_is_bounded_and_rewards_clearer_frames(self):
        ranges = [(5.0, 100.0), (10.0, 80.0), (5.0, 140.0)]
        low = thumbnail_tools._quality_score((5.0, 10.0, 5.0, 126.0), ranges)
        high = thumbnail_tools._quality_score((100.0, 80.0, 140.0, 126.0), ranges)
        self.assertGreaterEqual(low, 0.0)
        self.assertLessEqual(high, 100.0)
        self.assertGreater(high, low)

    @mock.patch.object(thumbnail_tools.subprocess, "run")
    def test_duration_probe_falls_back_to_container_duration(self, run):
        run.return_value = mock.Mock(
            returncode=0,
            stdout='{"streams":[{"duration":"N/A"}],"format":{"duration":"123.75"}}',
            stderr="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.mp4"
            source.write_bytes(b"fixture")
            self.assertEqual(thumbnail_tools._probe_duration("ffprobe", source), 123.75)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow is not installed in this test environment")
    def test_gmr_thumbnail_is_exported_as_1280x720_jpeg(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "frame.png"
            Image.new("RGB", (640, 360), (45, 95, 150)).save(source)
            output = thumbnail_tools.render_gmr_thumbnail(source, root / "thumb.jpg", "ဖုံးကွယ်ထားတဲ့ အမှန်တရား")
            with Image.open(output) as result:
                self.assertEqual(result.size, (1280, 720))
                self.assertEqual(result.format, "JPEG")

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow is not installed in this test environment")
    def test_portrait_thumbnail_preserves_source_pixels_with_blurred_fill(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "portrait.png"
            image = Image.new("RGB", (100, 200), (40, 120, 190))
            for y in range(10):
                for x in range(100):
                    image.putpixel((x, y), (0, 0, 0))
            image.save(source)
            output = thumbnail_tools.render_gmr_thumbnail(source, root / "portrait_thumb.jpg", "လျှို့ဝှက်အမှန်တရား")
            with Image.open(output) as result:
                self.assertEqual(result.size, (1280, 720))
                self.assertLess(max(result.getpixel((640, 20))), 35)


class PublisherMcpClientTests(unittest.TestCase):
    def test_arbitrary_mcp_tool_names_are_rejected_before_starting_server(self):
        with self.assertRaisesRegex(ValueError, "not enabled"):
            call_tool("delete_all_videos", {}, repository_root=ROOT)

    def test_allowlist_covers_every_documented_publisher_tool(self):
        self.assertEqual(publisher_mcp_client._ALLOWED_TOOLS, {
            "preview_upload", "upload_video", "get_video_status", "set_custom_thumbnail",
            "upload_caption_track", "add_video_to_playlist", "reconcile_uncertain_upload",
        })

    def test_setup_check_is_local_and_uses_the_selected_app_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = root / "youtube_publisher" / "secrets" / "client_secret.json"
            secret.parent.mkdir(parents=True)
            secret.write_text("placeholder only; setup check must not read this", encoding="utf-8")
            with mock.patch.object(publisher_mcp_client, "_mcp_v2_server_available", return_value=True), \
                 mock.patch.object(publisher_mcp_client, "_module_available", return_value=True):
                report = publisher_mcp_client.check_publisher_setup(root)
        self.assertTrue(report["ready_for_preview"])
        self.assertTrue(report["ready_for_upload"])
        self.assertFalse(report["network_used"])
        self.assertEqual(Path(report["oauth_client_path"]), secret.resolve())
        self.assertFalse(report["extended_token_exists"])
        self.assertIn(sys.executable, report["install_command"])
        self.assertNotIn("placeholder only", repr(report))

    def test_upload_uses_exact_manifest_snapshot_for_reconciliation(self):
        class Var:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

        class Text:
            def get(self, *_args):
                return "မြန်မာဖော်ပြချက်"

        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            manifest_path = job / "youtube_upload_manifest.json"
            manifest_path.write_text('{"video_path":"video.mp4","captions_path":"captions.srt"}', encoding="utf-8")
            calls = []
            tab = object.__new__(PrepareTab)
            tab.job_dir = job
            tab._pending_upload_manifest = manifest_path
            tab.title_var = Var("မထင်မှတ်သော ခရီး")
            tab.privacy_var = Var("private")
            tab.description = Text()
            tab.thumbnail_path_var = Var("thumbnail.jpg")
            tab._confirm_upload = lambda _payload: True
            tab._call_mcp = lambda name, args, callback: calls.append((name, args))
            PrepareTab._upload_after_preview(tab, {
                "status": "ready_for_review",
                "manifest": {
                    "title": "မထင်မှတ်သော ခရီး (Retold by GMR)", "video_path": "video.mp4",
                    "privacy_status": "private", "description": "00:00 The First Shadow",
                    "tags": [], "thumbnail_path": "thumbnail.jpg",
                },
            })
            snapshot = job / "youtube_upload_attempt_manifest.json"
            self.assertEqual(snapshot.read_bytes(), manifest_path.read_bytes())
            self.assertEqual(tab._pending_upload_manifest, snapshot)
            self.assertEqual(calls[0][0], "upload_video")
            self.assertEqual(calls[0][1]["manifest_path"], str(snapshot))

    def test_selected_env_exposes_only_youtube_settings_to_publisher(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "GEMINI_API_KEY=secret\nOPENROUTER_API_KEY=secret2\n"
                "YOUTUBE_CLIENT_SECRETS_FILE=credentials.json\nYOUTUBE_ALLOW_PUBLIC_UPLOADS=false\n"
                "YOUTUBE_ACCESS_TOKEN=do-not-forward-this\n",
                encoding="utf-8",
            )
            tab = object.__new__(PrepareTab)
            tab.environment_path = lambda: str(env_file)
            env = PrepareTab._publisher_environment(tab)
            self.assertEqual(env, {
                "YOUTUBE_CLIENT_SECRETS_FILE": "credentials.json",
                "YOUTUBE_ALLOW_PUBLIC_UPLOADS": "false",
            })

    def test_stdio_client_performs_mcp_handshake_and_decodes_tool_result(self):
        server_code = '''
import json, os, sys
negotiated = ""
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "initialize":
        requested = message["params"]["protocolVersion"]
        negotiated = requested
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": requested, "capabilities": {}, "serverInfo": {"name": "test", "version": "1"}}}), flush=True)
    elif method == "tools/call":
        print("YouTube upload progress: 41%", file=sys.stderr, flush=True)
        payload = json.dumps({
            "status": "ready_for_review", "network_used": False,
            "protocol": negotiated, "tool": message["params"]["name"],
            "seen": {
                "gemini": bool(os.getenv("GEMINI_API_KEY")),
                "openrouter": bool(os.getenv("OPENROUTER_API_KEY")),
                "youtube": os.getenv("YOUTUBE_CLIENT_SECRETS_FILE"),
                "youtube_token": bool(os.getenv("YOUTUBE_ACCESS_TOKEN")),
                "auto_upload": os.getenv("YOUTUBE_AUTO_UPLOAD_ENABLED"),
            },
        })
        result = {"content": [{"type": "text", "text": payload}], "isError": False}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
        break
        '''
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            server_dir = root / "youtube_publisher"
            server_dir.mkdir()
            (server_dir / "mcp_server.py").write_text(server_code, encoding="utf-8")
            with mock.patch.dict(os.environ, {
                "GEMINI_API_KEY": "private-gemini", "OPENROUTER_API_KEY": "private-openrouter",
            }):
                progress = []
                result = call_tool(
                    "preview_upload", {"manifest_path": "draft.json"}, repository_root=root,
                    environment={
                        "YOUTUBE_CLIENT_SECRETS_FILE": "credentials.json",
                        "YOUTUBE_ACCESS_TOKEN": "must-not-leak",
                    },
                    progress_callback=progress.append,
                )
        self.assertEqual(result["status"], "ready_for_review")
        self.assertFalse(result["network_used"])
        self.assertEqual(result["protocol"], "2025-11-25")
        self.assertEqual(result["tool"], "preview_upload")
        self.assertFalse(result["seen"]["gemini"])
        self.assertFalse(result["seen"]["openrouter"])
        self.assertEqual(result["seen"]["youtube"], "credentials.json")
        self.assertFalse(result["seen"]["youtube_token"])
        self.assertEqual(result["seen"]["auto_upload"], "false")
        self.assertEqual(progress, ["YouTube upload progress: 41%"])

    def test_stdio_client_rejects_unexpected_negotiated_protocol(self):
        server_code = "\n".join([
            "import json,sys",
            "for line in sys.stdin:",
            " message=json.loads(line)",
            " if message.get('method') == 'initialize':",
            "  result={'protocolVersion':'2026-07-28','capabilities':{},'serverInfo':{'name':'test','version':'1'}}",
            "  print(json.dumps({'jsonrpc':'2.0','id':message['id'],'result':result}),flush=True)",
            "  break",
        ]) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            server_dir = root / "youtube_publisher"
            server_dir.mkdir()
            (server_dir / "mcp_server.py").write_text(server_code, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "unsupported legacy protocol"):
                call_tool("preview_upload", {}, repository_root=root)

    def test_prepare_review_edits_preserve_existing_caption_and_schedule_fields(self):
        class Var:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

        tab = object.__new__(PrepareTab)
        tab.manifest = {
            "captions_path": "captions.srt", "caption_language": "my", "caption_name": "Burmese",
            "playlist_id": "playlist-1", "publish_at": "2026-11-20T10:00:00Z",
            "default_language": "my", "localizations": {"my": {"title": "မြန်မာ"}},
        }
        tab.privacy_var = Var("private")
        tab.notify_var = Var(True)
        tab.made_for_kids_var = Var("No")
        tab.synthetic_var = Var("Yes")
        tab.rights_reviewed_var = Var(True)
        tab.ai_reviewed_var = Var(True)
        tab.thumbnail_path_var = Var("thumbnail.jpg")
        fields = PrepareTab._review_fields(tab)
        self.assertEqual(fields["captions_path"], "captions.srt")
        self.assertEqual(fields["publish_at"], "2026-11-20T10:00:00Z")
        self.assertEqual(fields["playlist_id"], "playlist-1")
        self.assertEqual(fields["thumbnail_path"], "thumbnail.jpg")


if __name__ == "__main__":
    unittest.main()
