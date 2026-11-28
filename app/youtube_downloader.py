"""MP4-first YouTube downloader + color grading pipeline (adapted)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

STYLE_NAMES = ("Cinematic", "Thriller", "Warm Western")
COLOR_FILTERS = {
    "Cinematic": "eq=contrast=1.12:brightness=-0.018:saturation=1.08:gamma=0.96,colorbalance=rs=-0.025:gs=0.000:bs=0.025",
    "Thriller": "eq=contrast=1.24:brightness=-0.055:saturation=0.82:gamma=0.92,colorbalance=rs=-0.025:gs=-0.005:bs=0.055",
    "Warm Western": "eq=contrast=1.08:brightness=0.008:saturation=1.12:gamma=1.02,colorbalance=rs=0.075:gs=0.025:bs=-0.055",
}
ENCODE_THREADS = "2"
ENCODE_PRESET = "veryfast"
ENCODE_CRF = "21"
ENCODE_AUDIO_BITRATE = "160k"
RESOLUTIONS = ("Best available", "2160p / 4K", "1440p", "1080p", "720p", "480p", "360p")


@dataclass
class DownloadItem:
    url: str
    resolution: str
    style: str


def is_url(text: str) -> bool:
    return text.strip().lower().startswith(("http://", "https://"))


def height_for_resolution(resolution: str) -> int | None:
    return {"Best available": None, "2160p / 4K": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480, "360p": 360}.get(resolution)


def probe_duration(source_path: Path, ffprobe: str = "ffprobe") -> float:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(source_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    try:
        return max(0.001, float(result.stdout.strip()))
    except (ValueError, TypeError):
        return 0.0


def download_one(url: str, dest_dir: Path, resolution: str, ffmpeg_path: str, progress_cb: Callable[[str], None] | None = None) -> tuple[dict[str, Any], Path]:
    if yt_dlp is None:
        raise RuntimeError("yt-dlp not installed")
    dest_dir.mkdir(parents=True, exist_ok=True)
    height = height_for_resolution(resolution)
    fmt = "bestvideo*+bestaudio/best" if height is None else f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
    progress_cb = progress_cb or (lambda _m: None)

    def hook(data):
        if data.get("status") == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes", 0)
            percent = downloaded / total * 100 if total else 0
            progress_cb(f"Downloading: {percent:.1f}%")
        elif data.get("status") == "finished":
            progress_cb("Preparing MP4...")

    options = {
        "outtmpl": str(dest_dir / "%(title)s [%(id)s].%(ext)s"),
        "format": fmt,
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
        "windowsfilenames": True,
        "continuedl": True,
        "ffmpeg_location": ffmpeg_path,
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
        prepared = Path(downloader.prepare_filename(info))
    source_path = prepared.with_suffix(".mp4")
    if not source_path.exists():
        candidates = sorted(dest_dir.glob(f"{prepared.stem}.*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            source_path = candidates[0]
    if not source_path.exists():
        raise FileNotFoundError("Download completed but source MP4 could not be located")
    return info, source_path


def color_grade(source_path: Path, output_path: Path, style: str, ffmpeg_path: str, progress_cb: Callable[[str], None] | None = None) -> Path:
    progress_cb = progress_cb or (lambda _m: None)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    duration = probe_duration(source_path, "ffprobe")
    # ffprobe may not be on PATH; try ffmpeg path dir
    ffprobe = str(Path(ffmpeg_path).with_name("ffprobe.exe")) if Path(ffmpeg_path).suffix else "ffprobe"
    if not Path(ffprobe).is_file():
        ffprobe = "ffprobe"
    duration = probe_duration(source_path, ffprobe)
    vf = COLOR_FILTERS.get(style, COLOR_FILTERS["Cinematic"])
    command = [
        ffmpeg_path, "-y", "-nostats", "-stats_period", "0.25", "-progress", "pipe:1",
        "-threads", ENCODE_THREADS,
        "-i", str(source_path),
        "-vf", vf, "-c:v", "libx264", "-preset", ENCODE_PRESET,
        "-crf", ENCODE_CRF, "-threads", ENCODE_THREADS, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", ENCODE_AUDIO_BITRATE, "-movflags", "+faststart",
        str(output_path),
    ]
    with tempfile.TemporaryFile(mode="w+b") as error_log:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=error_log,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        while True:
            line = process.stdout.readline()
            if not line:
                break
            if "out_time_ms=" not in line:
                continue
            try:
                elapsed = int(line.split("=", 1)[1].strip()) / 1_000_000
                percent = min(99.9, max(0.0, elapsed / duration * 100)) if duration else 0.0
                progress_cb(f"Color grading: {percent:.1f}%")
            except (ValueError, ZeroDivisionError):
                continue
        return_code = process.wait()
        error_log.seek(0)
        stderr = error_log.read().decode("utf-8", errors="replace")
    if return_code != 0:
        raise RuntimeError("FFmpeg color grading failed: " + stderr[-600:])
    progress_cb("Color grading complete.")
    return output_path
