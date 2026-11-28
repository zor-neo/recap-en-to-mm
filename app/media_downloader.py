"""Video download helper: yt-dlp for site URLs, requests fallback for direct files."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, Iterable

LogFn = Callable[[str], None]


def is_url(text: str) -> bool:
    return text.strip().lower().startswith(("http://", "https://"))


def list_formats(url: str) -> list[dict[str, str]]:
    try:
        import yt_dlp
    except ImportError:
        return []
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    formats = []
    for f in info.get("formats") or []:
        height = f.get("height")
        ext = f.get("ext") or ""
        fmt_id = f.get("format_id")
        if not fmt_id:
            continue
        if height:
            label = f"{height}p {ext}".strip()
        else:
            label = f.get("format_note") or f.get("ext") or str(fmt_id)
        if label not in {x["label"] for x in formats}:
            formats.append({"id": str(fmt_id), "label": label})
    # prefer higher resolutions first
    def key(x):
        num = "".join(ch for ch in x["label"] if ch.isdigit())
        return int(num) if num else 0
    formats.sort(key=key, reverse=True)
    if not formats:
        formats.append({"id": "best", "label": "best"})
    return formats


def download_url(url: str, dest_dir: Path, format_id: str = "best", progress: Callable[[str], None] | None = None, ffmpeg_path: str | None = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        import yt_dlp
        progress_cb = progress or (lambda _m: None)

        def hook(d):
            if d.get("status") == "downloading":
                progress_cb(f"Downloading: {d.get('_percent_str', '').strip()} {d.get('_speed_str', '').strip()}")
            elif d.get("status") == "finished":
                progress_cb("Download finished, processing...")

        opts = {
            "outtmpl": str(dest_dir / "%(title).80s.%(ext)s"),
            "format": format_id if format_id and format_id != "best" else "bestvideo+bestaudio/best",
            "merge_output_format": "mp4",
            **({"ffmpeg_location": ffmpeg_path} if ffmpeg_path else {}),
            "progress_hooks": [hook],
            "quiet": True,
            "no_warnings": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
        path = Path(filename)
        if path.suffix.lower() not in {".mp4", ".mkv", ".webm", ".mov"}:
            # find newest video
            vids = sorted(dest_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
            for v in vids:
                if v.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}:
                    path = v
                    break
        if path.is_file():
            return path.resolve()
    except Exception as exc:
        if progress:
            progress(f"yt-dlp failed: {exc}; trying direct download")
    # direct fallback
    import requests
    name = url.split("?")[0].rstrip("/").split("/")[-1] or "downloaded_video.mp4"
    if "." not in name:
        name += ".mp4"
    target = dest_dir / name
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with target.open("wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
    return target.resolve()
