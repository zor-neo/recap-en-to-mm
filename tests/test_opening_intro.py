from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
import re
import json
import array
import struct
import math
import wave
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from opening_intro import (  # noqa: E402
    OPENING_AUDIO_LAYER_VERSION,
    OPENING_AUDIO_PREP_VERSION,
    OPENING_DURATION_SECONDS,
    CC_REMINDER_START_SECONDS,
    cc_reminder_window,
    concat_opening_and_story,
    mix_opening_audio_layer,
    opening_bgm_start_floor,
    opening_leadin_seconds,
    prepare_opening_audio,
    render_opening_video,
    write_silence_wav,
    write_chapter_title_ass,
)
import core  # noqa: E402
from core import spoken_text  # noqa: E402

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")


class OpeningTextTests(unittest.TestCase):
    def test_cc_reminder_is_a_five_second_overlay_and_never_extends_video(self):
        self.assertEqual(CC_REMINDER_START_SECONDS, 5.0)
        self.assertEqual(cc_reminder_window(30.0, opening_enabled=True), (5.0, 10.0))
        self.assertEqual(cc_reminder_window(30.0, opening_enabled=True, start_seconds=8.1), (8.1, 13.1))
        self.assertEqual(cc_reminder_window(7.2, opening_enabled=True), (5.0, 7.2))
        self.assertIsNone(cc_reminder_window(5.0, opening_enabled=True))
        self.assertIsNone(cc_reminder_window(30.0, opening_enabled=False))

    def test_first_retained_narration_follows_opening_and_natural_pause(self):
        self.assertEqual(opening_leadin_seconds(opening_enabled=True, natural_pause_seconds=0.7), 4.7)
        self.assertEqual(opening_leadin_seconds(opening_enabled=True), OPENING_DURATION_SECONDS)
        self.assertEqual(opening_leadin_seconds(opening_enabled=False), 0.0)

    def test_bgm_floor_waits_for_the_packaged_opening_audio_tail(self):
        self.assertEqual(opening_bgm_start_floor(8.0), 10.0)
        self.assertEqual(opening_bgm_start_floor(11.0), 12.5)
        self.assertEqual(OPENING_AUDIO_LAYER_VERSION, "startaudio-supplied-level-summed-peak-protection-v2")
        self.assertEqual(OPENING_AUDIO_PREP_VERSION, "startaudio-24khz-stereo-pcm-v1")

    def test_uppercase_initialisms_are_spoken_as_burmese_letter_names(self):
        self.assertEqual(spoken_text("GMR AI CIA"), "ဂျီ၊ အမ်၊ အာ အေ၊ အိုင် စီ၊ အိုင်၊ အေ")
        self.assertEqual(spoken_text("STOP"), "STOP")

    def test_unchanged_tts_clip_can_be_reused_after_its_basename_shifts(self):
        segment = {"video_start": 10.0, "video_end": 16.0, "narration": "same Burmese narration"}
        fingerprint = core.segment_fingerprint(segment, "edge-voice-v1")
        content = core.segment_content_fingerprint(segment)
        with tempfile.TemporaryDirectory() as tmp:
            cached = Path(tmp) / "old_segment_name.wav"
            cached.write_bytes(b"x" * 2001)
            record = {"fingerprint": fingerprint, "content_fingerprint": content,
                      "file": str(cached), "tts_provider": "Edge TTS"}
            result = core.find_audio_segment_cache_record(
                {"old-basename": record}, fingerprint, content, allow_cross_provider=False,
            )
        self.assertIs(result, record)

    def test_title_ass_uses_typewriter_reveal_and_bold_cinematic_style(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "chapters.ass"
            result = write_chapter_title_ass(
                [{"title": "Into the Unknown", "start_seconds": 12.5, "duration_seconds": 3.0}],
                (1920, 1080), out,
            )
            text = result.read_text(encoding="utf-8-sig")
            self.assertIn("Georgia", text)
            self.assertIn(",-1,0,1,", text)  # bold style
            self.assertIn("{\\k6}I", text)
            self.assertIn("Into the Unknown", re.sub(r"\{[^}]*\}", "", text))

    def test_more_than_three_words_are_not_rendered(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "chapters.ass"
            result = write_chapter_title_ass(
                [{"title": "This Title Has Four Words", "start_seconds": 1, "duration_seconds": 3}],
                (1920, 1080), out,
            )
            self.assertIsNone(result)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not on PATH")
class OpeningFFmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.opening = self.root / "opening.mp4"
        self.story = self.root / "story.mp4"
        self.voice = self.root / "voice.wav"
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=red:size=320x180:rate=30:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=400:duration=2",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(self.opening),
        ], check=True)
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=blue:size=640x360:rate=30:duration=5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(self.story),
        ], check=True)
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
            "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(self.voice),
        ], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def duration(self, media: Path) -> float:
        result = subprocess.run([
            FFPROBE, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(media),
        ], capture_output=True, text=True, check=True)
        return float(result.stdout.strip())

    @staticmethod
    def wav_rms(path: Path, seconds: float = 1.0) -> float:
        with wave.open(str(path), "rb") as reader:
            frames = reader.readframes(min(reader.getnframes(), int(reader.getframerate() * seconds)))
            samples = array.array("h")
            samples.frombytes(frames)
            return math.sqrt(sum(value * value for value in samples) / max(1, len(samples)))

    def test_four_second_opening_plus_natural_pause_holds_before_story(self):
        leadin_seconds = opening_leadin_seconds(True, 0.7)
        opener = render_opening_video(
            FFMPEG, self.opening, self.root / "opening_4_7s.mp4", leadin_seconds, (640, 360), "libx264",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"],
        )
        self.assertAlmostEqual(self.duration(opener), 4.7, delta=0.15)
        streams = subprocess.run([
            FFPROBE, "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", str(opener),
        ], capture_output=True, text=True, check=True)
        self.assertEqual([row["codec_type"] for row in json.loads(streams.stdout)["streams"]], ["video"])
        full = concat_opening_and_story(
            FFMPEG, opener, self.story, self.root / "full.mp4",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"],
        )
        self.assertAlmostEqual(self.duration(full), 9.7, delta=0.2)

    def test_portrait_opening_honors_each_frame_fill_policy(self):
        for mode in ("blur", "black", "crop"):
            with self.subTest(fill_mode=mode):
                video = render_opening_video(
                    FFMPEG, self.opening, self.root / f"portrait_{mode}.mp4", 1.5, (180, 320), "libx264",
                    ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "32"],
                    fill_mode=mode,
                )
                probe = subprocess.run([
                    FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                    "-of", "csv=s=x:p=0", str(video),
                ], capture_output=True, text=True, check=True)
                self.assertEqual(probe.stdout.strip(), "180x320")
                self.assertAlmostEqual(self.duration(video), 1.5, delta=0.15)

    def test_packaged_audio_layer_is_mixed_to_longest_source_in_program_format(self):
        mixed = mix_opening_audio_layer(FFMPEG, self.voice, self.opening, self.root / "mixed.wav")
        self.assertTrue(mixed.is_file())
        self.assertAlmostEqual(self.duration(mixed), 2.0, delta=0.15)
        probe = subprocess.run([
            FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels",
            "-of", "json", str(mixed),
        ], capture_output=True, text=True, check=True)
        stream = json.loads(probe.stdout)["streams"][0]
        self.assertEqual((int(stream["sample_rate"]), int(stream["channels"])), (24000, 1))
        self.assertGreater(self.wav_rms(mixed), self.wav_rms(self.voice) * 1.1,
                           "the supplied audio layer should remain audible over the program audio")

    def test_opening_audio_prepares_reusable_24khz_stereo_pcm_without_changing_duration(self):
        prepared = prepare_opening_audio(FFMPEG, self.opening, self.root / "start_audio_24khz_stereo.wav")
        self.assertAlmostEqual(self.duration(prepared), 2.0, delta=0.15)
        probe = subprocess.run([
            FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels",
            "-of", "json", str(prepared),
        ], capture_output=True, text=True, check=True)
        stream = json.loads(probe.stdout)["streams"][0]
        self.assertEqual((int(stream["sample_rate"]), int(stream["channels"])), (24000, 2))
        cached = prepare_opening_audio(FFMPEG, self.opening, prepared)
        self.assertEqual(cached, prepared)
        self.assertTrue(prepared.with_suffix(prepared.suffix + ".json").is_file())

    def test_four_second_opening_plus_natural_pause_then_tts_uses_native_format(self):
        first_tts_start = opening_leadin_seconds(True, 0.7)
        leadin = write_silence_wav(self.root / "opening_silence_4_7s.wav", first_tts_start, self.voice)
        self.assertAlmostEqual(self.duration(leadin), 4.7, delta=0.001)
        opening_video = render_opening_video(
            FFMPEG, self.opening, self.root / "opening_scene_4_7s.mp4", first_tts_start, (640, 360), "libx264",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"],
        )
        self.assertAlmostEqual(self.duration(opening_video), 4.7, delta=0.1)

        mismatched = self.root / "foreign_48k_stereo.wav"
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(self.voice),
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(mismatched),
        ], check=True)
        joined = self.root / "native_join.wav"
        core.concat_audio(FFMPEG, [leadin, self.voice, mismatched], joined, self.root)
        self.assertAlmostEqual(self.duration(joined), first_tts_start + 1.0 + 1.0, delta=0.02)
        probe = subprocess.run([
            FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels",
            "-of", "json", str(joined),
        ], capture_output=True, text=True, check=True)
        stream = json.loads(probe.stdout)["streams"][0]
        self.assertEqual((int(stream["sample_rate"]), int(stream["channels"])), (24000, 1))

    def test_short_program_holds_last_picture_until_opening_audio_finishes(self):
        held = core.extend_video_to_duration(
            FFMPEG, FFPROBE, self.story, self.root / "story_held.mp4", 6.0, "libx264", "1080",
        )
        self.assertAlmostEqual(self.duration(held), 6.0, delta=0.15)

    def test_duration_mismatch_guard_blocks_truncated_mux(self):
        self.assertAlmostEqual(core._require_duration_match(4.7, 4.71, label="test"), 0.2)
        with self.assertRaisesRegex(RuntimeError, "duration mismatch"):
            core._require_duration_match(1200.0, 300.0, label="test")

    def test_chapter_title_ass_filter_renders_on_the_final_video(self):
        opened = render_opening_video(
            FFMPEG, self.opening, self.root / "opening_4s.mp4", 4.0, (640, 360), "libx264",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"],
        )
        full = concat_opening_and_story(
            FFMPEG, opened, self.story, self.root / "full.mp4",
            ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"],
        )
        rendered = core.apply_production_overlays(
            FFMPEG, full, self.root / "chapter_overlay.mp4",
            {"_chapter_title_events": [{"title": "Into the Unknown", "start_seconds": 4.5,
                                         "duration_seconds": 3.0}]},
            "libx264", self.root / "work", frame_size=(640, 360), quality="1080",
            layout={"ratio": "16:9", "fill": "crop"},
        )
        self.assertTrue(Path(rendered).is_file())
        self.assertAlmostEqual(self.duration(Path(rendered)), 9.0, delta=0.2)
        self.assertTrue((self.root / "work" / "chapter_titles.ass").is_file())

    def test_cc_reminder_is_a_five_second_video_only_overlay(self):
        image = self.root / "cc.png"
        image.write_bytes(b"PNG placeholder for mocked FFmpeg")
        output = self.root / "cc_overlay.mp4"

        def fake_ffmpeg(command, **_kwargs):
            Path(command[-1]).write_bytes(b"x" * 6000)
            return mock.Mock(returncode=0, stderr="")

        with mock.patch.object(core.subprocess, "run", side_effect=fake_ffmpeg) as run:
            rendered = core.apply_production_overlays(
                "ffmpeg", self.story, output,
                {"_cc_reminder": {"path": str(image), "start_seconds": 5.0, "end_seconds": 10.0}},
                "libx264", self.root / "cc_work", frame_size=(640, 360), quality="1080",
                layout={"ratio": "16:9", "fill": "crop"},
            )
        command = run.call_args.args[0]
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("between(t\\,5.000\\,10.000)", graph)
        self.assertIn("-an", command)
        self.assertIn("-loop", command)
        self.assertEqual(Path(rendered), output)

    def test_cc_overlay_on_moving_scene_keeps_existing_video_and_audio_timeline(self):
        encoder_args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"]
        leadin_seconds = opening_leadin_seconds(True, 0.7)
        opening = render_opening_video(
            FFMPEG, self.opening, self.root / "opening_4_7s.mp4", leadin_seconds,
            (320, 180), "libx264", encoder_args, fill_mode="crop",
        )
        moving_story = self.root / "moving_story.mp4"
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
            "testsrc2=size=320x180:rate=30:duration=6", "-an", *encoder_args, "-pix_fmt", "yuv420p",
            str(moving_story),
        ], check=True)
        full_video = concat_opening_and_story(
            FFMPEG, opening, moving_story, self.root / "full_moving.mp4", encoder_args,
        )

        def png_chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        reminder_png = self.root / "transparent_cc_test.png"
        reminder_png.write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00"))
            + png_chunk(b"IEND", b"")
        )
        overlaid = core.apply_production_overlays(
            FFMPEG, full_video, self.root / "cc_moving_overlay.mp4",
            {"_cc_reminder": {"path": str(reminder_png), "start_seconds": 5.0, "end_seconds": 10.0},
             "_brand_overlay_path": str(self.root / "no-brand.png"), "logo_enabled": False},
            "libx264", self.root / "cc_motion_work", frame_size=(320, 180), quality="1080",
            layout={"ratio": "16:9", "fill": "crop"},
        )
        self.assertAlmostEqual(self.duration(full_video), 10.7, delta=0.15)
        self.assertAlmostEqual(self.duration(Path(overlaid)), self.duration(full_video), delta=0.05)

        sampled_frames = []
        for seconds in (5.1, 5.6, 6.1, 6.6, 7.1, 7.6, 8.1, 8.6, 9.1, 9.6):
            frame = subprocess.run([
                FFMPEG, "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(overlaid),
                "-frames:v", "1", "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "pipe:1",
            ], capture_output=True, check=True)
            sampled_frames.append(frame.stdout)
        self.assertGreaterEqual(len(set(sampled_frames)), 8, "the reminder window must show continuing moving footage")

        narration = self.root / "six_second_narration.wav"
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
            "sine=frequency=500:sample_rate=24000:duration=6", "-ac", "1", "-ar", "24000",
            "-c:a", "pcm_s16le", str(narration),
        ], check=True)
        leadin = write_silence_wav(self.root / "four_second_plus_pause_leadin.wav", opening_leadin_seconds(True, 0.7), narration)
        program_audio = self.root / "opening_pause_plus_narration.wav"
        core.concat_audio(FFMPEG, [leadin, narration], program_audio, self.root)
        self.assertAlmostEqual(self.duration(program_audio), 10.7, delta=0.02)
        muxed = self.root / "cc_motion_av.mp4"
        core.mux_audio(FFMPEG, Path(overlaid), program_audio, muxed)
        self.assertAlmostEqual(self.duration(muxed), 10.7, delta=0.15)


if __name__ == "__main__":
    unittest.main()
