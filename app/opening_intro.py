from __future__ import annotations

import hashlib
import json
import re
import subprocess
import wave
from pathlib import Path
from typing import Any


OPENING_VERSION = "gmr-opening-v6-four-second-opening-natural-pause"
OPENING_DURATION_SECONDS = 4.0
CC_REMINDER_START_SECONDS = 5.0
CC_REMINDER_DURATION_SECONDS = 5.0
OPENING_AUDIO_LAYER_VERSION = "startaudio-supplied-level-summed-peak-protection-v2"
OPENING_AUDIO_PREP_VERSION = "startaudio-24khz-stereo-pcm-v1"
OPENING_BGM_EARLIEST_SECONDS = 10.0
OPENING_BGM_SAFETY_GAP_SECONDS = 1.5
OPENING_MIX_PEAK_LIMIT_LINEAR = 0.89125  # -1 dBFS on the summed layer


def _run(cmd: list[str], *, label: str) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"{label} failed: {(p.stderr or p.stdout)[-3000:]}")


def opening_bgm_start_floor(opening_audio_duration: float) -> float:
    """Keep AI-selected story music clear of the packaged opening audio and its tail."""
    duration = max(0.0, float(opening_audio_duration))
    return max(OPENING_BGM_EARLIEST_SECONDS, duration + OPENING_BGM_SAFETY_GAP_SECONDS)


def opening_leadin_seconds(opening_enabled: bool, natural_pause_seconds: float = 0.0) -> float:
    """Place retained narration after the four-second opener and its natural pause."""
    if not opening_enabled:
        return 0.0
    try:
        pause = max(0.0, min(10.0, float(natural_pause_seconds)))
    except (TypeError, ValueError):
        pause = 0.0
    return OPENING_DURATION_SECONDS + pause


def cc_reminder_window(final_duration: float, *, opening_enabled: bool,
                       start_seconds: float | None = None) -> tuple[float, float] | None:
    """Time the CC reminder as an overlay on the existing video, never as timeline content."""
    if not opening_enabled:
        return None
    start = max(0.0, float(CC_REMINDER_START_SECONDS if start_seconds is None else start_seconds))
    end = min(max(0.0, float(final_duration)), start + CC_REMINDER_DURATION_SECONDS)
    return (start, end) if end > start else None


def prepare_opening_audio(ffmpeg: str, source_audio: Path, prepared_wav: Path,
                          *, sample_rate: int = 24000, channels: int = 2,
                          log=lambda _text: None) -> Path:
    """Prepare a reusable TTS-friendly PCM copy without changing the provided MP3's gain or fade."""
    source_audio, prepared_wav = Path(source_audio), Path(prepared_wav)
    if not source_audio.is_file():
        raise FileNotFoundError(f"Packaged opening audio not found: {source_audio}")
    digest = hashlib.sha256(source_audio.read_bytes()).hexdigest()
    manifest = prepared_wav.with_suffix(prepared_wav.suffix + ".json")
    expected = {"version": OPENING_AUDIO_PREP_VERSION, "source_sha256": digest,
                "sample_rate": int(sample_rate), "channels": int(channels)}
    if prepared_wav.is_file() and manifest.is_file():
        try:
            saved = json.loads(manifest.read_text(encoding="utf-8"))
            with wave.open(str(prepared_wav), "rb") as reader:
                valid_pcm = (reader.getframerate() == sample_rate and reader.getnchannels() == channels
                             and reader.getsampwidth() == 2 and reader.getnframes() > 0)
            if saved == expected and valid_pcm:
                log(f"♻️ Prepared opening-audio PCM reuse ({sample_rate} Hz/{channels}ch; source MP3 unchanged)")
                return prepared_wav
        except Exception:
            pass
    prepared_wav.parent.mkdir(parents=True, exist_ok=True)
    temp = prepared_wav.with_name(prepared_wav.stem + ".partial.wav")
    _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source_audio),
          "-vn", "-ar", str(sample_rate), "-ac", str(channels), "-c:a", "pcm_s16le", str(temp)],
         label="Opening audio PCM preparation")
    with wave.open(str(temp), "rb") as reader:
        if reader.getframerate() != sample_rate or reader.getnchannels() != channels or reader.getnframes() <= 0:
            temp.unlink(missing_ok=True)
            raise RuntimeError("Prepared opening audio does not match the requested PCM sample rate/channel layout")
    temp.replace(prepared_wav)
    manifest.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"🎚️ Prepared reusable opening audio: {sample_rate} Hz/{channels}ch PCM; no added gain, fade, or EQ")
    return prepared_wav


def mix_opening_audio_layer(ffmpeg: str, program_audio: Path, opening_audio: Path, output_wav: Path,
                            *, program_volume_percent: int = 100,
                            log=lambda _text: None) -> Path:
    """Overlay the user's already-faded MP3 without gain/fade/duck automation; protect summed peaks only."""
    program_audio, opening_audio, output_wav = Path(program_audio), Path(opening_audio), Path(output_wav)
    if not program_audio.is_file():
        raise FileNotFoundError(f"Narration/mix audio not found: {program_audio}")
    if not opening_audio.is_file():
        raise FileNotFoundError(f"Packaged opening audio not found: {opening_audio}")
    with wave.open(str(program_audio), "rb") as reader:
        sample_rate = int(reader.getframerate())
        channels = int(reader.getnchannels())
    if channels not in (1, 2):
        raise ValueError(f"Program audio must be mono or stereo PCM, got {channels} channels")
    layout = "mono" if channels == 1 else "stereo"
    gain = max(0.0, min(300.0, float(program_volume_percent))) / 100.0
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    program_filter = (
        f"[0:a:0]aresample={sample_rate},aformat=sample_rates={sample_rate}:channel_layouts={layout},"
        f"volume={gain:.6f}[program]"
    )
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(program_audio), "-i", str(opening_audio),
           "-filter_complex",
           program_filter + ";"
           f"[1:a:0]aresample={sample_rate},aformat=sample_rates={sample_rate}:channel_layouts={layout}[packaged];"
           "[program][packaged]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,"
           f"alimiter=limit={OPENING_MIX_PEAK_LIMIT_LINEAR:.5f}:attack=5:release=80:level=disabled[outa]",
           "-map", "[outa]", "-ar", str(sample_rate), "-ac", str(channels),
           "-c:a", "pcm_s16le", str(output_wav)]
    _run(cmd, label="Packaged opening audio layer mix")
    log(f"🎙️ Packaged Startaudio layered without gain/fade/duck automation; summed peaks capped at -1 dBFS; "
        f"technical format conversion to {sample_rate} Hz/{layout}; narration gain={program_volume_percent}%")
    return output_wav


def write_silence_wav(output: Path, duration_seconds: float, reference_wav: Path) -> Path:
    """Write exact PCM silence using the reference TTS clip's native sample rate and channels."""
    with wave.open(str(reference_wav), "rb") as reader:
        sample_rate = int(reader.getframerate())
        channels = int(reader.getnchannels())
    duration = max(0.0, float(duration_seconds))
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames = max(0, int(round(sample_rate * duration)))
    with wave.open(str(output), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(bytes(frames * channels * 2))
    return output


def render_opening_video(ffmpeg: str, source: Path, output: Path, duration: float,
                         frame_size: tuple[int, int], encoder: str, encoder_args: list[str],
                         *, fill_mode: str = "blur", log=lambda _text: None) -> Path:
    """Fit the supplied opener to the selected canvas using the user's frame-fill policy."""
    source, output = Path(source), Path(output)
    if not source.is_file():
        raise FileNotFoundError(f"Opening video not found: {source}")
    width, height = map(int, frame_size)
    duration = max(0.1, float(duration))
    output.parent.mkdir(parents=True, exist_ok=True)
    filter_complex = None
    if fill_mode == "crop":
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={width}:{height},tpad=stop_mode=clone:stop_duration=10,"
              f"trim=duration={duration:.6f},setpts=PTS-STARTPTS,fps=30,setsar=1,format=yuv420p")
    elif fill_mode == "black":
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,tpad=stop_mode=clone:stop_duration=10,"
              f"trim=duration={duration:.6f},setpts=PTS-STARTPTS,fps=30,setsar=1,format=yuv420p")
    else:
        vf = None
        filter_complex = (
            "[0:v]split=2[bgsrc][fgsrc];"
            f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height},gblur=sigma=28,eq=brightness=-0.12[bg];"
            f"[fgsrc]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            "format=yuva420p[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,tpad=stop_mode=clone:stop_duration=10,"
            f"trim=duration={duration:.6f},setpts=PTS-STARTPTS,fps=30,setsar=1,format=yuv420p[vout]"
        )
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source)]
    if filter_complex:
        cmd += ["-filter_complex", filter_complex, "-map", "[vout]"]
    else:
        cmd += ["-vf", vf]
    cmd += ["-an", "-t", f"{duration:.6f}", "-r", "30", *encoder_args, "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output)]
    _run(cmd, label="Opening-video preparation")
    log(f"🎞️ Opening video prepared at {width}×{height} for {duration:.2f}s ({encoder})")
    return output


def concat_opening_and_story(ffmpeg: str, opening: Path, story: Path, output: Path,
                             encoder_args: list[str], *, log=lambda _text: None) -> Path:
    """Concatenate the greeting opener and already frame-locked story video, without audio re-timing."""
    opening, story, output = Path(opening), Path(story), Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    graph = "[0:v]fps=30,setsar=1,format=yuv420p[v0];[1:v]fps=30,setsar=1,format=yuv420p[v1];"
    graph += "[v0][v1]concat=n=2:v=1:a=0,format=yuv420p[vout]"
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(opening), "-i", str(story),
           "-filter_complex", graph, "-map", "[vout]", "-an", *encoder_args,
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
    _run(cmd, label="Opening/story video splice")
    log("🔗 Opening replaced/prepended on the video timeline; the complete Smart Sync story follows intact")
    return output


def _ass_time(seconds: float) -> str:
    cs = max(0, int(round(float(seconds) * 100)))
    hours, rem = divmod(cs, 360000)
    minutes, rem = divmod(rem, 6000)
    whole, centiseconds = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{whole:02d}.{centiseconds:02d}"


def write_chapter_title_ass(events: list[dict[str, Any]], frame_size: tuple[int, int], output: Path,
                            *, quality_scale: float = 1.0) -> Path | None:
    """Create bold top-safe Georgia titles with a short per-character ASS karaoke reveal."""
    valid = []
    for item in events:
        title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
        try:
            start = float(item.get("start_seconds", 0.0))
            duration = float(item.get("duration_seconds", 3.0))
        except (TypeError, ValueError):
            continue
        if title and len(title.split()) <= 3 and start >= 0 and duration >= 1.0:
            valid.append((start, duration, title))
    if not valid:
        return None

    width, height = map(int, frame_size)
    scale = max(0.35, min(1.0, float(quality_scale)))
    font_size = max(26, int(round(82 * scale)))
    x, y = width // 2, max(font_size + 16, int(round(height * 0.22)))
    rows = [
        "[Script Info]", "ScriptType: v4.00+", "WrapStyle: 2", "ScaledBorderAndShadow: yes",
        f"PlayResX: {width}", f"PlayResY: {height}", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Chapter,Georgia,{font_size},&H00E6D8B0,&HFFB0D8E6,&H88000000,&H00000000,-1,0,1,{max(3, round(4*scale))},{max(1, round(2*scale))},8,50,50,50,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for start, duration, title in valid:
        clean = title.replace("\\", "").replace("{", "").replace("}", "").replace("\n", " ")
        reveal = "".join(f"{{\\k6}}{char}" for char in clean)
        end = start + duration
        text = f"{{\\an8\\pos({x},{y})\\fad(120,350)\\bord{max(3, round(4*scale))}\\shad{max(1, round(2*scale))}}}{reveal}"
        rows.append(f"Dialogue: 2,{_ass_time(start)},{_ass_time(end)},Chapter,,0,0,0,,{text}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(rows) + "\n", encoding="utf-8-sig")
    return output


def escape_filter_path(path: str | Path) -> str:
    value = str(Path(path).resolve()).replace("\\", "/")
    return value.replace(":", r"\:").replace("'", r"\'")
