"""Cinematic color grading helper using ffmpeg."""
from __future__ import annotations

import subprocess
from pathlib import Path


CINEMATIC_FILTER = (
    "eq=contrast=1.08:saturation=0.88:brightness=-0.02,"
    "colorbalance=rs=0.03:gs=-0.01:bs=-0.05:rm=0.02:gm=0.0:bm=-0.03,"
    "unsharp=5:5:0.6:5:5:0.0"
)


def grade_video(ffmpeg: str, source: Path, output: Path, preset: str = "cinematic") -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    if preset != "cinematic":
        vf = "null"
    else:
        vf = CINEMATIC_FILTER
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source),
        "-vf", vf,
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-c:a", "copy",
        str(output),
    ]
    subprocess.run(cmd, check=True)
    if not output.is_file() or output.stat().st_size < 1000:
        raise RuntimeError("Color grading failed")
    return output
