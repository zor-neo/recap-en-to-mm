"""Output ratio (16:9 / 9:16 / 1:1 / Original) with Blur / Black / Crop fill, render and preview."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import core  # noqa: E402
import preview_tools  # noqa: E402

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")


class LayoutTests(unittest.TestCase):
    def test_canvas_sizes(self):
        self.assertEqual(core.output_canvas("16:9", 1280, 720), (1920, 1080))
        self.assertEqual(core.output_canvas("9:16", 1280, 720), (1080, 1920))
        self.assertEqual(core.output_canvas("1:1", 1280, 720), (1080, 1080))
        self.assertEqual(core.output_canvas("Original", 1280, 720), (1280, 720))
        self.assertEqual(core.output_canvas("Original", 2160, 3840), (1080, 1920))  # long side capped at 1920
        self.assertEqual(core.output_canvas("Original", 0, 0), (1920, 1080))

    def test_brand_png_selection_follows_output_canvas_orientation(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            landscape = assets / "Neon Psychedelic Glitch Camouflage_16_9.png"
            portrait = assets / "Neon Psychedelic Glitch Camouflage_9_16.png"
            landscape.touch()
            portrait.touch()
            self.assertEqual(core._select_brand_overlay((1920, 1080), assets), (landscape, "16_9"))
            self.assertEqual(core._select_brand_overlay((1080, 1920), assets), (portrait, "9_16"))
            self.assertEqual(core._select_brand_overlay((1080, 1080), assets), (landscape, "16_9"))
        self.assertEqual(core.BRAND_OVERLAY_OPACITY, 0.01)

    def test_16_9_crop_is_the_old_filter(self):
        vf, zoom = core._visual_filters(True, 1.05, None)
        self.assertEqual(vf, "hflip,scale=2016:1134:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,format=yuv420p")
        same, _ = core._visual_filters(True, 1.05, core.frame_layout("16:9", "blur", 1920, 1080))
        self.assertEqual(same, vf)  # a 16:9 source on a 16:9 frame: nothing to fill

    def test_9_16_blur_and_black_keep_the_whole_picture(self):
        blur, _ = core._visual_filters(False, 1.0, core.frame_layout("9:16", "blur", 1920, 1080))
        self.assertIn("split=2", blur)
        self.assertIn("boxblur", blur)
        self.assertIn("overlay=0:656", blur)  # 1080x608 picture centred on 1080x1920
        black, _ = core._visual_filters(False, 1.0, core.frame_layout("9:16", "black", 1920, 1080))
        self.assertIn("pad=1080:1920:0:656:color=black", black)
        crop, _ = core._visual_filters(False, 1.0, core.frame_layout("9:16", "crop", 1920, 1080))
        self.assertIn("crop=1080:1920", crop)

    def test_only_lightweight_portrait_gifs_are_offered_and_fit_geometry_matches(self):
        self.assertEqual(core.available_background_gifs(),
                         ("verticalBG_540x960.gif", "verticalBF2_540x960.gif"))
        self.assertIsNone(core.resolve_background_gif("verticalBG.gif"))
        layout = core.frame_layout("9:16", "black", 640, 360)
        self.assertEqual(core._background_foreground_rect(layout), (0, 656, 1080, 608))
        crop_layout = core.frame_layout("9:16", "crop", 640, 360)
        self.assertEqual(core._background_foreground_rect(crop_layout), (0, 0, 1080, 1920))

    def test_gif_background_is_ignored_outside_9_16(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "not-needed.mp4"
            result = core.apply_production_overlays(
                "ffmpeg", source, Path(tmp) / "out.mp4",
                {"_background_gif_path": "verticalBG_540x960.gif",
                 "_brand_overlay_path": "_skip_brand_overlay.png", "logo_enabled": False},
                "libx264", Path(tmp), frame_size=(1920, 1080),
                layout=core.frame_layout("16:9", "blur", 640, 360),
            )
        self.assertEqual(result, source)

    def test_animated_logo_gif_is_resolved_only_from_overlay_png(self):
        asset = core.resolve_animated_logo_gif()
        self.assertIsNotNone(asset)
        self.assertEqual(asset.name, "blur_mask.gif")
        self.assertEqual(asset.parent.name, "overlayPNG")
        self.assertIsNone(core.resolve_animated_logo_gif("other.gif"))


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not on PATH")
class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.src = cls.dir / "src.mp4"
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=size=640x360:rate=30:duration=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(cls.src)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _size_and_frames(self, path: Path) -> tuple[int, int, int]:
        out = subprocess.run([FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height,nb_read_frames", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True).stdout.strip().split(",")
        return int(out[0]), int(out[1]), int(out[2])

    def _raw_crop(self, path: Path, x: int, y: int, width: int = 32, height: int = 32) -> bytes:
        result = subprocess.run(
            [FFMPEG, "-v", "error", "-i", str(path), "-vf", f"crop={width}:{height}:{x}:{y}",
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, check=True,
        )
        return result.stdout

    def test_parts_come_out_in_the_chosen_shape_and_frame_count(self):
        self.assertEqual(core.probe_video_size(FFPROBE, self.src), (640, 360))
        seg = {"video_start": 0.0, "video_end": 2.0}
        cases = [("9:16", "blur", (1080, 1920)), ("9:16", "black", (1080, 1920)), ("9:16", "crop", (1080, 1920)),
                 ("1:1", "blur", (1080, 1080)), ("Original", "blur", (640, 360)), ("16:9", "crop", (1920, 1080))]
        for ratio, fill, size in cases:
            out = self.dir / f"part_{ratio.replace(':', 'x')}_{fill}.mp4"
            layout = core.frame_layout(ratio, fill, 640, 360)
            core.render_video_part(FFMPEG, self.src, out, seg, 2.5, "libx264", mirror_video=True, zoom_factor=1.1,
                                   frame_count=75, layout=layout)
            self.assertEqual(self._size_and_frames(out), (*size, 75), (ratio, fill))

    def test_slow_motion_with_holds_also_uses_the_ratio(self):
        out = self.dir / "hybrid.mp4"
        core.render_video_part(FFMPEG, self.src, out, {"video_start": 0.0, "video_end": 1.0}, 3.0, "libx264",
                               smooth_freeze_fallback=True, max_video_slow=1.35, frame_count=90,
                               layout=core.frame_layout("9:16", "blur", 640, 360))
        self.assertEqual(self._size_and_frames(out), (1080, 1920, 90))

    def test_overlays_follow_the_frame_size(self):
        base = self.dir / "base_9x16.mp4"
        core.render_video_part(FFMPEG, self.src, base, {"video_start": 0.0, "video_end": 1.0}, 1.0, "libx264",
                               frame_count=30, layout=core.frame_layout("9:16", "black", 640, 360))
        logo = self.dir / "logo.png"
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=red:s=200x100", "-frames:v", "1", str(logo)], check=True)
        overlay_logs = []
        out = core.apply_production_overlays(
            FFMPEG, base, self.dir / "decorated.mp4",
            {"blur_boxes": [{"x": 0.9, "y": 0.95, "w": 0.3, "h": 0.2}], "logo_enabled": True, "logo_path": str(logo),
             "logo_position": [0.8, 0.05], "logo_width_fraction": 0.16},
            "libx264", self.dir, log=overlay_logs.append, frame_size=(1080, 1920))
        self.assertEqual(self._size_and_frames(out), (1080, 1920, 30))
        self.assertTrue(any("Camouflage_9_16.png" in line and "1% opacity, full video" in line
                            for line in overlay_logs), overlay_logs)

    def test_selected_gif_loops_behind_main_video_for_full_clip(self):
        layout = core.frame_layout("9:16", "black", 640, 360)
        base = self.dir / "base_for_gif.mp4"
        subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=1080x608:rate=30:duration=5", "-vf", "pad=1080:1920:0:656:color=black,setsar=1",
             "-frames:v", "150", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(base)], check=True,
        )
        for gif_name in core.available_background_gifs():
            with self.subTest(background=gif_name):
                logs = []
                overlays = {"_background_gif_path": gif_name, "logo_enabled": False}
                if gif_name == "verticalBF2_540x960.gif":
                    overlays["_brand_overlay_path"] = "_skip_brand_overlay.png"
                out = core.apply_production_overlays(
                    FFMPEG, base, self.dir / f"{Path(gif_name).stem}_background.mp4",
                    overlays,
                    "libx264", self.dir, log=logs.append, frame_size=(1080, 1920), layout=layout,
                )
                self.assertEqual(self._size_and_frames(out), (1080, 1920, 150))
                self.assertNotEqual(self._raw_crop(base, 500, 100), self._raw_crop(out, 500, 100),
                                    "the selected GIF should replace the black letterbox")
                self.assertTrue(any(gif_name in line and "looped behind video to its end" in line
                                    for line in logs), logs)
                if "_brand_overlay_path" not in overlays:
                    self.assertTrue(any("Camouflage_9_16.png" in line and "1% opacity" in line
                                        for line in logs), logs)

    def test_preview_can_show_selected_gif_behind_the_video(self):
        out = self.dir / "preview_gif.png"
        preview_tools.extract_preview_frame(
            FFMPEG, str(self.src), 1.0, 1.05, True, str(out), 216, 384,
            ratio="9:16", fill="black", source_size=(640, 360),
            background_gif="verticalBG_540x960.gif",
        )
        dims = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(dims, "216,384")

    def test_animated_logo_gif_stretches_and_loops_over_full_video(self):
        layout = core.frame_layout("16:9", "crop", 640, 360)
        source = self.dir / "animated_logo_source.mp4"
        subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=640x360:rate=30:duration=5", "-frames:v", "150", "-c:v", "libx264",
             "-pix_fmt", "yuv420p", str(source)], check=True,
        )
        logs = []
        output = core.apply_production_overlays(
            FFMPEG, source, self.dir / "animated_logo_overlay.mp4",
            {"logo_enabled": False,
             "logo_gif_boxes": [{"x": 0.10, "y": 0.12, "w": 0.80, "h": 0.18}],
             "_brand_overlay_path": "_skip_brand_overlay.png"},
            "libx264", self.dir, log=logs.append, frame_size=(640, 360), layout=layout,
        )
        self.assertEqual(self._size_and_frames(output), (640, 360, 150))
        self.assertNotEqual(self._raw_crop(source, 200, 60), self._raw_crop(output, 200, 60),
                            "the animated GIF should be visible inside its stretchable box")
        self.assertTrue(any("blur_mask.gif" in line and "1 box(es), looped over full video" in line
                            for line in logs), logs)

    def test_preview_frame_matches_the_ratio(self):
        out = self.dir / "preview.png"
        preview_tools.extract_preview_frame(FFMPEG, str(self.src), 1.0, 1.05, True, str(out), 216, 384,
                                            ratio="9:16", fill="blur", source_size=(640, 360))
        w, h, _frames = self._size_and_frames(out)
        self.assertEqual((w, h), (216, 384))


if __name__ == "__main__":
    unittest.main()
