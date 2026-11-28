from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

THUMBNAIL_WIDTH = 1280
THUMBNAIL_HEIGHT = 720
CANDIDATE_COUNT = 5
THUMBNAIL_ZOOM_FACTOR = 1.30


@dataclass(frozen=True)
class ThumbnailCandidate:
    timestamp: float
    score: float
    frame_path: str
    preview_path: str
    zoom_frame_path: str = ""


def _center_zoom_frame(cv2: Any, frame: Any, factor: float = THUMBNAIL_ZOOM_FACTOR) -> Any:
    """Create a centered digital zoom while preserving a full-resolution untouched source frame separately."""
    height, width = frame.shape[:2]
    factor = max(1.0, float(factor))
    crop_width = max(1, min(width, int(round(width / factor))))
    crop_height = max(1, min(height, int(round(height / factor))))
    left = max(0, (width - crop_width) // 2)
    top = max(0, (height - crop_height) // 2)
    crop = frame[top:top + crop_height, left:left + crop_width]
    return cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)


def _probe_duration(ffprobe: str, source: Path) -> float:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration:format=duration",
         "-of", "json", str(source)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode == 0:
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            payload = {}
        durations = [row.get("duration") for row in payload.get("streams", []) if isinstance(row, dict)]
        if isinstance(payload.get("format"), dict):
            durations.append(payload["format"].get("duration"))
        for row in durations:
            try:
                duration = float(row)
                if duration > 1.0:
                    return duration
            except (TypeError, ValueError):
                continue
    raise RuntimeError(f"Could not read source video duration: {(result.stderr or '')[-800:]}")


def _frame_metrics(cv2: Any, frame: Any) -> tuple[float, float, float, float]:
    small = cv2.resize(frame, (480, 270), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    contrast = float(gray.std())
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    saturation = float(hsv[:, :, 1].mean())
    brightness = float(gray.mean())
    return sharpness, contrast, saturation, brightness


def _quality_score(metrics: tuple[float, float, float, float], ranges: list[tuple[float, float]]) -> float:
    sharpness, contrast, saturation, brightness = metrics
    sharp_lo, sharp_hi = ranges[0]
    contrast_lo, contrast_hi = ranges[1]
    sat_lo, sat_hi = ranges[2]
    sharp = (math.log1p(sharpness) - math.log1p(sharp_lo)) / max(0.01, math.log1p(sharp_hi) - math.log1p(sharp_lo))
    contrast_norm = (contrast - contrast_lo) / max(0.01, contrast_hi - contrast_lo)
    saturation_norm = (saturation - sat_lo) / max(0.01, sat_hi - sat_lo)
    exposure = max(0.0, 1.0 - abs(brightness - 126.0) / 150.0)
    sharp = max(0.0, min(1.0, sharp))
    contrast_norm = max(0.0, min(1.0, contrast_norm))
    saturation_norm = max(0.0, min(1.0, saturation_norm))
    return round(100.0 * (0.42 * sharp + 0.28 * contrast_norm + 0.15 * saturation_norm + 0.15 * exposure), 1)


def extract_thumbnail_candidates(
    ffprobe: str,
    source_video: str | Path,
    output_dir: str | Path,
    *,
    story_start_seconds: float = 0.0,
    count: int = CANDIDATE_COUNT,
    sample_count: int = 36,
    force: bool = False,
) -> list[ThumbnailCandidate]:
    """Rank a spaced set of original-film frames by clarity, contrast, color and exposure.

    This is only an initial visual shortlist; a person chooses the meaningful scene.
    The frame itself is never synthesized or altered semantically.
    """
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("OpenCV is required for thumbnail frame selection. Install the project requirements first.") from exc

    source = Path(source_video).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Original source video is unavailable: {source}")
    count = max(1, min(int(count), 10))
    sample_count = max(count * 3, min(int(sample_count), 120))
    duration = _probe_duration(ffprobe, source)
    start = max(0.0, min(float(story_start_seconds or 0.0), duration - 1.0))
    start = min(max(start + 0.4, duration * 0.04), duration - 0.5)
    end = max(start + 0.2, duration - max(0.5, duration * 0.025))
    cache_key = hashlib.sha256(json.dumps({
        "source": str(source), "size": source.stat().st_size, "mtime_ns": source.stat().st_mtime_ns,
        "start": round(start, 3), "duration": round(duration, 3), "count": count,
        "sample_count": sample_count, "algorithm": 2, "zoom_factor": THUMBNAIL_ZOOM_FACTOR,
    }, sort_keys=True).encode("utf-8")).hexdigest()
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    manifest = target / "candidates.json"
    if not force and manifest.is_file():
        try:
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            cached = [ThumbnailCandidate(**row) for row in saved.get("candidates", [])]
            if saved.get("cache_key") == cache_key and len(cached) == count and all(
                Path(item.frame_path).is_file() and Path(item.preview_path).is_file()
                and Path(item.zoom_frame_path).is_file() for item in cached
            ):
                return cached
        except Exception:
            pass

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise RuntimeError("OpenCV could not open the original video for frame selection.")
    times = [start + (end - start) * (i + 0.5) / sample_count for i in range(sample_count)]
    samples: list[tuple[float, Any, tuple[float, float, float, float]]] = []
    try:
        for timestamp in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000.0)
            ok, frame = capture.read()
            if not ok or frame is None or frame.size == 0:
                continue
            samples.append((timestamp, frame, _frame_metrics(cv2, frame)))
    finally:
        capture.release()
    if not samples:
        raise RuntimeError("No usable frames were decoded from the original video.")
    ranges = [
        (min(item[2][index] for item in samples), max(item[2][index] for item in samples))
        for index in range(3)
    ]
    ranked = [(timestamp, frame, _quality_score(metrics, ranges)) for timestamp, frame, metrics in samples]
    ranked.sort(key=lambda item: item[2], reverse=True)
    min_gap = max(8.0, (end - start) / max(8.0, count * 2.0))
    chosen: list[tuple[float, Any, float]] = []
    for item in ranked:
        if all(abs(item[0] - old[0]) >= min_gap for old in chosen):
            chosen.append(item)
        if len(chosen) >= count:
            break
    if len(chosen) < count:
        chosen_times = {round(item[0], 4) for item in chosen}
        for item in ranked:
            if round(item[0], 4) not in chosen_times:
                chosen.append(item)
                chosen_times.add(round(item[0], 4))
            if len(chosen) >= count:
                break
    chosen.sort(key=lambda item: item[0])

    from PIL import Image

    candidates: list[ThumbnailCandidate] = []
    for index, (timestamp, frame, score) in enumerate(chosen, 1):
        frame_path = target / f"candidate_{index:02d}_source.png"
        zoom_frame_path = target / f"candidate_{index:02d}_zoom130.png"
        preview_path = target / f"candidate_{index:02d}_preview.png"
        if not cv2.imwrite(str(frame_path), frame, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
            raise RuntimeError(f"Could not save original video frame at {timestamp:.2f}s")
        zoomed = _center_zoom_frame(cv2, frame)
        if not cv2.imwrite(str(zoom_frame_path), zoomed, [cv2.IMWRITE_PNG_COMPRESSION, 3]):
            raise RuntimeError(f"Could not save the 130% zoomed frame at {timestamp:.2f}s")
        with Image.open(zoom_frame_path) as image:
            preview = image.convert("RGB")
            preview.thumbnail((480, 270), Image.Resampling.LANCZOS)
            preview.save(preview_path, format="PNG", optimize=True)
        candidates.append(ThumbnailCandidate(round(timestamp, 3), score, str(frame_path), str(preview_path),
                                             str(zoom_frame_path)))
    manifest.write_text(json.dumps({
        "cache_key": cache_key, "source_video": str(source), "story_start_seconds": round(start, 3),
        "candidate_count": len(candidates), "zoom_percent": int(round(THUMBNAIL_ZOOM_FACTOR * 100)),
        "score_note": "visual quality ranking only; human selects story relevance",
        "candidates": [asdict(item) for item in candidates],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return candidates


def _load_font(font_path: str | Path | None, size: int):
    from PIL import ImageFont

    options = []
    if font_path:
        options.append(Path(font_path).expanduser())
    options.extend((
        Path(r"C:\Windows\Fonts\mmrtext.ttf"),
        Path(r"C:\Windows\Fonts\mmrtextb.ttf"),
        Path(r"C:\Windows\Fonts\NotoSansMyanmar-Regular.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSansMyanmar-Regular.ttf"),
    ))
    for path in options:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size=size)
    except OSError:
        return ImageFont.load_default()


def _display_units(text: str) -> int:
    """Approximate shaped glyph count by excluding combining marks and whitespace."""
    return max(1, sum(1 for char in text if not char.isspace() and unicodedata.category(char)[0] != "M"))


def _wrap_ass_headline(text: str, max_units: int = 18) -> list[str]:
    words = str(text or "").split()
    if not words:
        return []
    lines: list[str] = []
    current: list[str] = []
    current_units = 0
    for word in words:
        units = _display_units(word)
        if current and current_units + units > max_units:
            lines.append(" ".join(current))
            current, current_units = [], 0
        current.append(word)
        current_units += units
    if current:
        lines.append(" ".join(current))
    if len(lines) > 3:
        lines = lines[:2] + [" ".join(lines[2:])]
    return lines


def build_thumbnail_ass(headline: str, font_name: str = "Myanmar Text") -> str:
    """Build a centered title card whose Burmese text is shaped by libass/HarfBuzz, not Pillow."""
    safe = " ".join(str(headline or "").replace("\\", "").replace("{", "").replace("}", "").split())
    lines = _wrap_ass_headline(safe)
    if not lines:
        raise ValueError("Thumbnail headline cannot be empty.")
    font_name = re.sub(r"[^\w .-]", "", str(font_name or "Myanmar Text"), flags=re.UNICODE).strip() or "Myanmar Text"
    longest = max(_display_units(line) for line in lines)
    font_size = max(38, min(72, int(72 * 18 / max(18, longest))))
    text = r"{\an5\pos(640,578)\q0}" + r"\N".join(lines)
    return "\n".join((
        "[Script Info]", "ScriptType: v4.00+", "WrapStyle: 0", "ScaledBorderAndShadow: yes",
        f"PlayResX: {THUMBNAIL_WIDTH}", f"PlayResY: {THUMBNAIL_HEIGHT}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Thumbnail,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&HAA000000,&H00000000,-1,0,1,4,1,5,100,100,0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 0,0:00:00.00,0:00:02.00,Thumbnail,,0,0,0,,{text}", "",
    ))


def _ass_font_family(font_path: str | Path | None) -> str:
    """Resolve the configured Myanmar-capable font to its installed family name for libass."""
    from subtitle_fonts import DEFAULT_FONT, myanmar_fonts

    if font_path:
        try:
            target = Path(font_path).expanduser().resolve()
            for family, paths in myanmar_fonts().items():
                if any(Path(path).expanduser().resolve() == target for path in paths):
                    return family
        except Exception:
            pass
    return DEFAULT_FONT


def render_thumbnail_headline(ffmpeg: str, base_image: Path, output: Path, headline: str,
                              *, font_path: str | Path | None = None) -> Path:
    """Burn a correctly shaped Burmese headline into the template via the project's libass filter."""
    from subtitle_fonts import ass_filter

    with tempfile.TemporaryDirectory(prefix="gmr-thumb-", dir=str(output.parent)) as temporary:
        work = Path(temporary)
        ass_path = work / "thumbnail_headline.ass"
        font_name = _ass_font_family(font_path)
        ass_path.write_text(build_thumbnail_ass(headline, font_name), encoding="utf-8-sig")
        font_file = Path(font_path).expanduser() if font_path else None
        if font_file is not None and font_file.is_file():
            fonts_dir = work / "fonts"
            fonts_dir.mkdir()
            shutil.copy2(font_file, fonts_dir / font_file.name)
            filter_value = f"ass={ass_path.name}:fontsdir=fonts"
        else:
            filter_value = ass_filter(ass_path, [font_name])
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(base_image),
             "-vf", filter_value, "-frames:v", "1", "-update", "1", "-q:v", "2", str(output)],
            cwd=str(work), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr or "FFmpeg did not create the thumbnail.").strip()[-1600:]
            raise RuntimeError(f"Could not render the Burmese thumbnail text with libass. {detail}")
    return output


def render_gmr_thumbnail(
    source_frame: str | Path,
    output_path: str | Path,
    headline: str,
    *,
    font_path: str | Path | None = None,
    logo_path: str | Path | None = None,
    ffmpeg_path: str = "ffmpeg",
) -> Path:
    """Upscale/enhance an original film frame and apply the fixed editable GMR graphic pattern."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

    source = Path(source_frame)
    if not source.is_file():
        raise FileNotFoundError(f"Selected original frame is missing: {source}")
    text = " ".join(str(headline or "").split()).strip()
    if not text:
        raise ValueError("Thumbnail headline cannot be empty.")
    if len(text) > 80:
        raise ValueError("Thumbnail headline is too long; keep the hook short and readable.")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as opened:
        original = opened.convert("RGB")
        backdrop = ImageOps.fit(original, (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT),
                                method=Image.Resampling.LANCZOS, centering=(0.5, 0.42))
        backdrop = backdrop.filter(ImageFilter.GaussianBlur(radius=26))
        foreground = ImageOps.contain(original, (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT),
                                      method=Image.Resampling.LANCZOS)
        base = backdrop.copy()
        base.paste(foreground, ((THUMBNAIL_WIDTH - foreground.width) // 2,
                                (THUMBNAIL_HEIGHT - foreground.height) // 2))
    base = ImageEnhance.Color(base).enhance(1.08)
    base = ImageEnhance.Contrast(base).enhance(1.08)
    base = ImageEnhance.Sharpness(base).enhance(1.12)

    # A stable charcoal/gold/red GMR system keeps each job recognizable while the movie frame changes.
    wash = Image.new("RGBA", (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT), (0, 0, 0, 0))
    wash_draw = ImageDraw.Draw(wash)
    for y in range(285, THUMBNAIL_HEIGHT):
        alpha = int(12 + 68 * max(0.0, (y - 285) / (THUMBNAIL_HEIGHT - 285)))
        wash_draw.line((0, y, THUMBNAIL_WIDTH, y), fill=(5, 8, 14, alpha))
    base = Image.alpha_composite(base.convert("RGBA"), wash)
    draw = ImageDraw.Draw(base)
    draw.rectangle((0, 0, 12, THUMBNAIL_HEIGHT), fill=(205, 42, 48, 245))
    draw.rounded_rectangle((48, 42, 236, 112), radius=16, fill=(8, 12, 20, 224), outline=(231, 185, 87, 245), width=2)
    brand_font = _load_font(None, 37)
    draw.text((68, 53), "GMR", font=brand_font, fill=(255, 223, 151, 255), stroke_width=1, stroke_fill=(0, 0, 0, 255))
    draw.text((156, 66), "RECAP", font=_load_font(None, 18), fill=(235, 239, 244, 245))
    if logo_path and Path(logo_path).is_file():
        with Image.open(logo_path) as logo:
            mark = logo.convert("RGBA")
            mark.thumbnail((150, 90), Image.Resampling.LANCZOS)
            base.alpha_composite(mark, (THUMBNAIL_WIDTH - mark.width - 44, 38))

    panel_top = 470
    draw.rounded_rectangle((42, panel_top, THUMBNAIL_WIDTH - 42, THUMBNAIL_HEIGHT - 34), radius=22,
                           fill=(8, 11, 18, 218), outline=(230, 177, 66, 235), width=2)
    draw.rounded_rectangle((42, panel_top, 56, THUMBNAIL_HEIGHT - 34), radius=6, fill=(211, 51, 54, 255))
    with tempfile.TemporaryDirectory(prefix="gmr-thumb-base-", dir=str(output.parent)) as temporary:
        base_image = Path(temporary) / "thumbnail_base.png"
        base.convert("RGB").save(base_image, format="PNG", optimize=True)
        return render_thumbnail_headline(
            ffmpeg_path, base_image, output, text, font_path=font_path,
        )
