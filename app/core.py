from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import re
import unicodedata
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from audio_postprocess import (
    BGM_MIX_VERSION, BGM_TARGET_LUFS, VOICE_EQ_PROFILE, VOICE_ONSET_EXCESS_THRESHOLD_DB,
    VOICE_ONSET_MAX_REDUCTION_DB, VOICE_PROCESS_VERSION, VOICE_TARGET_LUFS,
    VOICE_TRUE_PEAK_CEILING_DBTP, mix_voice_with_bgm, normalize_voice_audio,
)
from bgm_planner import load_bgm_catalog
from opening_intro import (
    OPENING_AUDIO_LAYER_VERSION, OPENING_AUDIO_PREP_VERSION, OPENING_DURATION_SECONDS,
    cc_reminder_window, concat_opening_and_story, escape_filter_path, mix_opening_audio_layer, opening_bgm_start_floor,
    opening_leadin_seconds, prepare_opening_audio, render_opening_video, write_chapter_title_ass, write_silence_wav,
)
from youtube_metadata import (
    has_duplicate_chapter_titles, is_generic_fallback_metadata, map_chapters_to_timing, merge_reviewed_localizations,
    write_publication_files,
)


LogFn = Callable[[str], None]
def _noop(_: str) -> None:
    pass


def _require_duration_match(expected: float, actual: float, *, label: str,
                            minimum_tolerance: float = 0.2,
                            relative_tolerance: float = 0.0002) -> float:
    tolerance = max(float(minimum_tolerance), abs(float(expected)) * float(relative_tolerance))
    difference = float(actual) - float(expected)
    if abs(difference) > tolerance:
        raise RuntimeError(
            f"{label} duration mismatch: expected {float(expected):.3f}s, got {float(actual):.3f}s "
            f"(diff {difference:+.3f}s; allowed ±{tolerance:.3f}s)"
        )
    return tolerance


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def resolve_binary(explicit: str | None, executable: str, common: Iterable[str] = ()) -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    candidates.extend(common)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    found = shutil.which(executable)
    if found:
        return found
    raise FileNotFoundError(f"{executable} မတွေ့ပါ။ config.json / PATH ကိုစစ်ပါ။")


# A user's PC got "WSServerHandshakeError: 403, message='Invalid response status'" on every try (2026-10-12):
# Microsoft's voice service refused the connection. It refuses many VPN / proxy servers: here the direct
# route worked while the same request through a v2rayN server got 403. edge-tts already corrects a wrong clock
# once. The "proxy" tries go through the PC's proxy (aiohttp does not read the Windows proxy by itself) for
# networks where only a proxy works, and the error says what to try.
EDGE_403_HELP = (
    "Microsoft's Edge voice service refused the connection (403). It refuses many VPN / proxy servers.\n"
    "1) If a VPN is on (v2rayN, Psiphon, 1.1.1.1 …), turn it off — or switch to another server — then press START / RESUME.\n"
    "2) Windows clock: Settings → Time & language → Set time automatically + the right time zone.\n"
    "3) Run INSTALL_REQUIREMENTS.bat again (it updates edge-tts).\n"
    "VPN ဖွင့်ထားရင် ပိတ်ပြီး (သို့) server ပြောင်းပြီး START / RESUME ပြန်နှိပ်ပါ။ ကွန်ပျူတာ နာရီ/Time zone မှန်မမှန်လည်း စစ်ပါ။"
)


def edge_proxy() -> str | None:
    """Proxy for the Edge TTS "proxy" tries: EDGE_TTS_PROXY / GEMINI_PROXY, else the Windows proxy, else a local
    v2rayN on 127.0.0.1:10808 when it is running, else none."""
    value = str(os.getenv("EDGE_TTS_PROXY") or os.getenv("GEMINI_PROXY") or "").strip()
    if value:
        return None if value.lower() in {"none", "direct", "off"} else value
    try:
        import urllib.request
        found = urllib.request.getproxies()
        value = str(found.get("https") or found.get("http") or "").strip()
        if value:
            return value if "://" in value else "http://" + value
    except Exception:
        pass
    try:
        with socket.create_connection(("127.0.0.1", 10808), timeout=0.2):
            return "http://127.0.0.1:10808"
    except OSError:
        return None


def is_edge_refused(error: BaseException | str) -> bool:
    text = str(error)
    return "403" in text or "WSServerHandshakeError" in text


class EdgeTTSEngine:
    """Local Edge-TTS adapter with resilient direct/system-route retries.

    Edge TTS uses a WebSocket service. ``NoAudioReceived`` is often a
    transport/route failure rather than a Smart Sync failure. Generate the
    MP3 in-process so the adapter can classify errors, back off, and try both
    a proxy-bypassed route and the inherited system/proxy route.
    """

    _PROXY_KEYS = (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
        "http_proxy", "https_proxy", "all_proxy",
        "NO_PROXY", "no_proxy",
    )
    _env_lock = threading.Lock()

    def __init__(self, *, ffmpeg: str, work_dir: Path, rate: str = "+0%", pitch: str = "+0Hz", log: LogFn = _noop) -> None:
        import importlib.util
        if importlib.util.find_spec("edge_tts") is None:
            raise RuntimeError("edge-tts မတွေ့ပါ။ pip install -U edge-tts လုပ်ပြီး ပြန်စမ်းပါ။")
        self.ffmpeg = ffmpeg
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.rate = str(rate or "+0%").strip()
        self.pitch = str(pitch or "+0Hz").strip()
        self.log = log
        self.VOICE_DATABASE: dict[str, dict[str, Any]] = {}
        self._counter = 0
        try:
            from importlib.metadata import version as _pkg_version
            edge_ver = _pkg_version("edge-tts")
        except Exception:
            edge_ver = "unknown"
        self.proxy = edge_proxy()
        self.log(f"✅ Edge TTS READY — version={edge_ver}, rate={self.rate}, pitch={self.pitch}"
                 + (f" | proxy tries via {self.proxy}" if self.proxy else ""))

    @staticmethod
    def _clean_text(text: str) -> str:
        value = unicodedata.normalize("NFC", str(text or ""))
        value = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in value)
        value = re.sub(r"\s+", " ", value).strip()
        if not value:
            raise RuntimeError("Edge TTS text is empty after cleanup.")
        if not any(ch.isalnum() for ch in value):
            raise RuntimeError(
                f"Edge TTS text contains no speakable letters/numbers: {value!r}. "
                "This is a translation placeholder, not a network failure."
            )
        return value

    async def _save_mp3_async(self, text: str, voice: str, mp3: Path, proxy: str | None = None) -> None:
        import edge_tts
        communicate = edge_tts.Communicate(
            text,
            voice=str(voice),
            rate=self.rate,
            pitch=self.pitch,
            proxy=proxy,
        )
        await communicate.save(str(mp3))

    def _synthesize_once(self, text: str, voice: str, mp3: Path, *, direct: bool) -> None:
        # edge_tts/aiohttp respects environment/system proxy settings. Some
        # setups need a proxy for Gemini while Edge TTS succeeds only direct.
        with self._env_lock:
            backup = {key: os.environ.get(key) for key in self._PROXY_KEYS}
            try:
                if direct:
                    for key in self._PROXY_KEYS:
                        os.environ.pop(key, None)
                    os.environ["NO_PROXY"] = "*"
                    os.environ["no_proxy"] = "*"
                asyncio.run(self._save_mp3_async(text, voice, mp3, None if direct else self.proxy))
            finally:
                for key, old_value in backup.items():
                    if old_value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = old_value

    def generate_channel99_voice(self, text: str, voice: str):
        clean_text = self._clean_text(text)
        self._counter += 1
        stem = f"edge_{self._counter:05d}_{hashlib.sha1(clean_text.encode('utf-8')).hexdigest()[:10]}"
        mp3 = self.work_dir / f"{stem}.mp3"
        wav = self.work_dir / f"{stem}.wav"
        mp3.unlink(missing_ok=True)
        wav.unlink(missing_ok=True)

        # The previous 0.5-second retry was too short for transient WebSocket
        # failures. Try direct twice, then inherited system/proxy twice.
        routes = [
            (True, "direct", 0.0),
            (True, "direct", 1.5),
            (False, "system/proxy", 2.5),
            (False, "system/proxy", 5.0),
        ]
        errors: list[str] = []
        for attempt, (direct, route_name, delay) in enumerate(routes, start=1):
            if delay:
                time.sleep(delay)
            mp3.unlink(missing_ok=True)
            try:
                self.log(
                    f"🌐 Edge TTS request {attempt}/{len(routes)} — {route_name} route | "
                    f"voice={voice} | chars={len(clean_text)}"
                )
                self._synthesize_once(clean_text, voice, mp3, direct=direct)
                if not mp3.is_file() or mp3.stat().st_size < 256:
                    raise RuntimeError("Edge TTS returned no usable MP3 data.")
                if attempt > 1:
                    self.log(f"✅ Edge TTS recovered on {route_name} route (attempt {attempt}/{len(routes)})")
                break
            except Exception as exc:
                name = type(exc).__name__
                msg = str(exc).strip()
                errors.append(f"{route_name}#{attempt}: {name}: {msg}")
                self.log(f"⚠️ Edge TTS {route_name} attempt {attempt}/{len(routes)} failed: {name}: {msg}")
        else:
            preview = clean_text[:160].replace("\n", " ")
            if all(is_edge_refused(e) for e in errors):
                raise RuntimeError(EDGE_403_HELP + "\n\nLast error: " + errors[-1][:300])
            raise RuntimeError(
                "Edge TTS service returned no audio after direct + system/proxy retries. "
                f"voice={voice}, rate={self.rate}, pitch={self.pitch}, chars={len(clean_text)}, "
                f"text_preview={preview!r}. Last errors: " + " | ".join(errors[-4:])
            )

        conv = subprocess.run(
            [self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(mp3),
             "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(wav)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        try:
            mp3.unlink(missing_ok=True)
        except Exception:
            pass
        if conv.returncode != 0 or not wav.is_file():
            raise RuntimeError("Edge TTS WAV conversion failed: " + (conv.stderr or "")[-2000:])
        return str(wav)


def _seconds(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    total = 0.0
    for part in text.split(":"):
        total = total * 60.0 + float(part)
    return total


def normalize_segments(plan: dict[str, Any]) -> list[dict[str, Any]]:
    raw = plan.get("segments")
    if not isinstance(raw, list) or not raw:
        raise ValueError("smart_sync_plan.json ထဲမှာ timestamp-resolved 'segments' မရှိပါ။")
    out: list[dict[str, Any]] = []
    for source_index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        text = str(item.get("narration", item.get("text", ""))).strip()
        start = _seconds(item.get("video_start", item.get("start", 0.0)))
        end = _seconds(item.get("video_end", item.get("end", 0.0)))
        if not text or end <= start + 0.01:
            continue
        out.append({
            "segment_id": len(out) + 1,
            "source_index": source_index,
            "source_unit_id": item.get("atomic_id", item.get("id", source_index + 1)),
            "video_start": round(max(0.0, start), 3),
            "video_end": round(max(0.0, end), 3),
            "narration": text,
        })
    if not out:
        raise ValueError("အသုံးပြုလို့ရတဲ့ narration + timestamp segments မရှိပါ။")
    out.sort(key=lambda x: (x["video_start"], x["video_end"]))
    for i, seg in enumerate(out, 1):
        seg["segment_id"] = i
    return out


def _stamp(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000.0)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}h{m:02d}m{s:02d}s{ms:03d}"


def segment_basename(seg: dict[str, Any]) -> str:
    return f"S{int(seg['segment_id']):04d}_{_stamp(float(seg['video_start']))}__{_stamp(float(seg['video_end']))}"


# English glosses in brackets ("ဂူ (Gu)") are not read by the Burmese voice (2026-10-12).
_GLOSS_RE = re.compile(r"\s*\((?=[^)]*[A-Za-z])[^)]*\)")
_LATIN_RUN_RE = re.compile(r"[A-Za-z][A-Za-z'\u2019\-]*")
_INITIALISM_RE = re.compile(r"(?<![A-Za-z0-9])(?:GMR|CIA|FBI|AI)(?![A-Za-z0-9])")
_INITIALISM_SPOKEN = {
    "GMR": "ဂျီ၊ အမ်၊ အာ",
    "AI": "အေ၊ အိုင်",
    "CIA": "စီ၊ အိုင်၊ အေ",
    "FBI": "အက်ဖ်၊ ဘီ၊ အိုင်",
}


def spoken_text(text: str) -> str:
    """The narration for TTS: drop English glosses and spell approved initialisms as Burmese letter names."""
    value = str(text or "")
    bare = _GLOSS_RE.sub("", value)
    bare = _INITIALISM_RE.sub(lambda match: _INITIALISM_SPOKEN[match.group(0)], bare)
    if bare != value and any(ch.isalpha() for ch in bare):
        return re.sub(r"\s+", " ", bare).strip()
    return re.sub(r"\s+", " ", bare).strip()


def without_english(text: str) -> str:
    """Last try for a line Edge TTS gave no audio for: the English words left out."""
    return re.sub(r"\s+", " ", _LATIN_RUN_RE.sub(" ", str(text or ""))).strip()


def segment_fingerprint(seg: dict[str, Any], voice: str) -> str:
    payload = {
        "voice": voice,
        "video_start": seg["video_start"],
        "video_end": seg["video_end"],
        "narration": seg["narration"],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def segment_content_fingerprint(seg: dict[str, Any]) -> str:
    """Provider-independent source/timing identity used only for saved fallback resume."""
    payload = {
        "video_start": round(float(seg["video_start"]), 6),
        "video_end": round(float(seg["video_end"]), 6),
        "narration": str(seg["narration"]),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def audio_segment_cache_reusable(
    record: dict[str, Any],
    path: Path,
    expected_fingerprint: str,
    content_fingerprint: str,
    *,
    allow_cross_provider: bool,
) -> bool:
    """Reuse valid saved audio; cross-provider reuse is limited to a recorded fallback job."""
    if not path.is_file() or path.stat().st_size <= 1000:
        return False
    if record.get("fingerprint") == expected_fingerprint:
        return True
    if not allow_cross_provider:
        return False
    saved_content = record.get("content_fingerprint")
    if not saved_content and record.get("text") is not None:
        try:
            saved_content = segment_content_fingerprint({
                "video_start": record.get("video_start"),
                "video_end": record.get("video_end"),
                "narration": record.get("text"),
            })
        except (KeyError, TypeError, ValueError):
            saved_content = None
    return saved_content == content_fingerprint


def find_audio_segment_cache_record(
    records: dict[str, Any],
    expected_fingerprint: str,
    content_fingerprint: str,
    *,
    allow_cross_provider: bool,
) -> dict[str, Any] | None:
    """Find a still-valid cached clip under an older segment basename."""
    for record in records.values():
        if not isinstance(record, dict):
            continue
        cached_path = Path(str(record.get("file") or ""))
        if audio_segment_cache_reusable(
            record, cached_path, expected_fingerprint, content_fingerprint,
            allow_cross_provider=allow_cross_provider,
        ):
            return record
    return None


def probe_duration(ffprobe: str, path: Path) -> float:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr[-2000:]}")
    return float(result.stdout.strip())


def replace_audio_atomically(produced_path: Path, destination: Path, ffprobe: str) -> float:
    """Validate a newly generated WAV before replacing the cached segment atomically."""
    produced_path, destination = Path(produced_path), Path(destination)
    if not produced_path.is_file():
        raise RuntimeError(f"Generated audio file does not exist: {produced_path}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = destination.with_name(f".{destination.stem}.{os.getpid()}.pending.wav")
    try:
        shutil.copy2(produced_path, staged)
        duration = probe_duration(ffprobe, staged)
        if not duration > 0.05:
            raise RuntimeError(f"Generated audio duration invalid: {staged}")
        os.replace(staged, destination)
        return duration
    finally:
        staged.unlink(missing_ok=True)


def map_video_time_to_audio_time(source_time: float, timing: list[dict[str, Any]]) -> float:
    """Map a Whisper/source-video cue onto the concatenated narration timeline."""
    if not timing:
        return max(0.0, float(source_time))
    value = max(0.0, float(source_time))
    rows = sorted(timing, key=lambda row: float(row.get("video_start", 0.0)))
    first = rows[0]
    if value <= float(first.get("video_start", 0.0)):
        return max(0.0, float(first.get("audio_start", 0.0)))
    for row in rows:
        v0, v1 = float(row.get("video_start", 0.0)), float(row.get("video_end", 0.0))
        a0, a1 = float(row.get("audio_start", 0.0)), float(row.get("audio_end", 0.0))
        if v0 <= value <= v1:
            ratio = 0.0 if v1 <= v0 else (value - v0) / (v1 - v0)
            return max(0.0, a0 + max(0.0, min(1.0, ratio)) * (a1 - a0))
    for left, right in zip(rows, rows[1:]):
        left_end = float(left.get("video_end", 0.0))
        right_start = float(right.get("video_start", left_end))
        if left_end < value < right_start:
            a0, a1 = float(left.get("audio_end", 0.0)), float(right.get("audio_start", 0.0))
            ratio = (value - left_end) / max(1e-9, right_start - left_end)
            return max(0.0, a0 + ratio * (a1 - a0))
    return max(0.0, float(rows[-1].get("audio_end", 0.0)))


def _concat_list_line(path: Path) -> str:
    p = str(path.resolve()).replace("\\", "/")
    p = p.replace("'", "'\\''")
    return f"file '{p}'"


def trim_edge_silence(
    source: Path,
    target: Path,
    *,
    keep_lead: float = 0.05,
    keep_tail: float = 0.20,
    min_duration: float = 0.0,
    threshold_db: float = -50.0,
) -> tuple[Path, float]:
    """Short pauses: cut the silence Edge TTS puts before (~0.2 s) and after (~0.8 s) each clip.

    Joined clips then pause keep_lead + keep_tail (~0.25 s, like a sentence break) instead of ~1 s.
    A clip is never made shorter than min_duration: below source window / max_video_speed Smart
    Sync would have to cut the picture, so there a longer pause is kept. Pauses inside the clip
    are untouched and the source WAV (the TTS cache) is never changed.
    Returns (file to use, its duration).
    """
    import wave

    import numpy as np

    with wave.open(str(source), "rb") as reader:
        params = reader.getparams()
        raw = reader.readframes(params.nframes)
    rate = int(params.framerate or 1)
    if params.sampwidth != 2 or not params.nframes:
        return source, params.nframes / float(rate)
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, params.nchannels)
    duration = len(samples) / rate
    window = max(1, rate // 100)  # 10 ms
    count = len(samples) // window
    if not count:
        return source, duration
    blocks = samples[: count * window].astype(np.float32).reshape(count, window, params.nchannels)
    level = np.sqrt(np.mean(blocks ** 2, axis=(1, 2))) / 32768.0
    loud = np.nonzero(level > 10 ** (threshold_db / 20.0))[0]
    if not loud.size:
        return source, duration
    start = max(0.0, loud[0] * window / rate - keep_lead)
    end = min(duration, (loud[-1] + 1) * window / rate + keep_tail)
    if end - start < min_duration:
        end = min(duration, start + min_duration)
        start = max(0.0, end - min_duration)
    first, last = int(round(start * rate)), int(round(end * rate))
    if first <= 0 and last >= len(samples):
        return source, duration
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_mtime >= source.stat().st_mtime:
        try:
            with wave.open(str(target), "rb") as existing:
                if existing.getnframes() == last - first:
                    return target, (last - first) / rate
        except (wave.Error, EOFError):
            pass
    partial = target.with_name(target.stem + ".partial.wav")
    with wave.open(str(partial), "wb") as writer:
        writer.setnchannels(params.nchannels)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(samples[first:last].tobytes())
    partial.replace(target)
    return target, (last - first) / rate


def concat_audio(ffmpeg: str, parts: list[Path], output: Path, work_dir: Path,
                 *, log: LogFn = _noop) -> None:
    if not parts:
        raise ValueError("Audio parts မရှိပါ။")
    parts = [Path(part) for part in parts]
    try:
        with wave.open(str(parts[0]), "rb") as reference:
            target_format = (reference.getframerate(), reference.getnchannels(), reference.getsampwidth())
    except (OSError, EOFError, wave.Error) as exc:
        raise RuntimeError(f"First narration part is not a readable PCM WAV: {parts[0]}") from exc
    target_rate, target_channels, target_width = target_format
    normalized_dir = work_dir / "audio_concat_native_format"
    normalized_parts: list[Path] = []
    converted = 0
    for index, part in enumerate(parts):
        try:
            with wave.open(str(part), "rb") as reader:
                current_format = (reader.getframerate(), reader.getnchannels(), reader.getsampwidth())
        except (OSError, EOFError, wave.Error):
            current_format = None
        if current_format == target_format and target_width == 2:
            normalized_parts.append(part)
            continue
        normalized_dir.mkdir(parents=True, exist_ok=True)
        normalized = normalized_dir / f"part_{index:05d}.wav"
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(part), "-vn",
               "-ar", str(target_rate), "-ac", str(target_channels), "-c:a", "pcm_s16le", str(normalized)]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            raise RuntimeError(f"Audio format normalization failed for {part.name}: {result.stderr[-3000:]}")
        normalized_parts.append(normalized)
        converted += 1
    if converted:
        log(f"🔄 Normalized {converted} audio segment(s) to native TTS format "
            f"{target_rate} Hz/{target_channels} channel(s) before concat")
    list_file = work_dir / "audio_parts.txt"
    list_file.write_text("\n".join(_concat_list_line(p) for p in normalized_parts) + "\n", encoding="utf-8")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-c:a", "pcm_s16le", str(output),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"Audio concat failed:\n{result.stderr[-4000:]}")


def _sync_filter(
    source_duration: float,
    target_duration: float,
    *,
    max_video_speed: float = 1.25,
    max_video_slow: float = 1.35,
    smooth_freeze_fallback: bool = False,
    max_freeze_hold: float = 0.75,
) -> tuple[str, dict[str, float]]:
    """Recap-style hybrid timing plan for one timestamp segment.

    - Normal case: exact setpts to the actual TTS duration.
    - Audio much shorter: cap speed-up at max_video_speed, then trim.
    - Audio much longer: cap slow-down at max_video_slow.  When the requested
      stretch exceeds that visual limit, the caller may distribute short
      freeze holds across the segment instead of making motion unnaturally slow.
    """
    if source_duration <= 0.01 or target_duration <= 0.01:
        raise ValueError("Smart Sync duration invalid")
    max_speed = max(1.0, float(max_video_speed))
    max_slow = max(1.0, float(max_video_slow))
    desired = target_duration / source_duration
    min_factor = 1.0 / max_speed

    if desired < min_factor:
        applied = min_factor
        adjusted = source_duration * applied
        return (
            f"trim=duration={source_duration:.6f},setpts={applied:.9f}*(PTS-STARTPTS),trim=duration={target_duration:.6f},setpts=PTS-STARTPTS,fps=30",
            {
                "desired_factor": desired,
                "applied_factor": applied,
                "source_duration": source_duration,
                "target_duration": target_duration,
                "freeze_duration": 0.0,
                "freeze_count": 0.0,
                "hybrid_used": 0.0,
            },
        )

    if desired <= max_slow or not smooth_freeze_fallback:
        # With fallback disabled this deliberately behaves like V0.2.4 exact sync.
        applied = desired
        return (
            f"trim=duration={source_duration:.6f},setpts={applied:.9f}*(PTS-STARTPTS),fps=30",
            {
                "desired_factor": desired,
                "applied_factor": applied,
                "source_duration": source_duration,
                "target_duration": target_duration,
                "freeze_duration": 0.0,
                "freeze_count": 0.0,
                "hybrid_used": 0.0,
            },
        )

    applied = max_slow
    adjusted = source_duration * applied
    freeze_duration = max(0.0, target_duration - adjusted)
    # The filter string is not used for the hybrid case; render_video_part builds
    # a split/concat graph so the hold time is distributed across the segment.
    return (
        "",
        {
            "desired_factor": desired,
            "applied_factor": applied,
            "source_duration": source_duration,
            "target_duration": target_duration,
            "freeze_duration": freeze_duration,
            "freeze_count": 0.0,
            "hybrid_used": 1.0,
            "max_freeze_hold": max(0.15, float(max_freeze_hold)),
        },
    )


OUTPUT_RATIOS = ("16:9", "9:16", "1:1", "Original")
FRAME_FILLS = ("blur", "black", "crop")  # fit on a blurred copy / fit with black bars / crop to fill
OUTPUT_LONG_SIDE = 1920


def _even(value: float) -> int:
    return max(2, int(round(float(value) / 2.0)) * 2)


def probe_video_size(ffprobe: str, path: Path | str) -> tuple[int, int]:
    """Width/height of the first video stream as ffmpeg decodes it (phone rotation applied)."""
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr[-1200:]}")
    streams = (json.loads(result.stdout or "{}").get("streams") or [{}])
    video = streams[0] if streams else {}
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    rotation = 0
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = int(round(float(side["rotation"])))
            except (TypeError, ValueError):
                pass
    if not rotation:
        try:
            rotation = int(round(float((video.get("tags") or {}).get("rotate", 0) or 0)))
        except (TypeError, ValueError):
            rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return width, height


# Video quality (2026-10-24, user: "low-end PCs take very long"). Measured on 4 CPU threads, 20 s of a real
# video, 9:16 blur: 1080p medium crf18 52.5 s, 720p veryfast crf20 9.3 s, 480p superfast crf23 3.6 s.
# The layout (title / logo / text / subtitle sizes, preview) stays designed on the 1080 frame; only the
# rendered frame and the encoder settings change, and pixel sizes are scaled by the same factor.
VIDEO_QUALITIES = {"1080": 1.0, "720": 720 / 1080, "480": 480 / 1080}
QUALITY_LABELS = {"1080": "1080p — best (slow on PCs without NVIDIA)", "720": "720p — faster",
                  "480": "480p — fastest (low-end PCs)"}
_X264_ARGS = {"1080": ["-preset", "medium", "-crf", "18"], "720": ["-preset", "veryfast", "-crf", "20"],
              "480": ["-preset", "superfast", "-crf", "23"]}
_NVENC_ARGS = {"1080": ["-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0"],
               "720": ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0"],
               "480": ["-preset", "p3", "-rc", "vbr", "-cq", "24", "-b:v", "0"]}


def video_quality(value: Any) -> str:
    text = str(value or "").strip().lower().removesuffix("p")
    return text if text in VIDEO_QUALITIES else "1080"


def quality_scale(value: Any) -> float:
    return VIDEO_QUALITIES[video_quality(value)]


def output_canvas(ratio: str, source_w: int = 0, source_h: int = 0, quality: str = "1080") -> tuple[int, int]:
    """Final frame size at 1080 quality: 16:9 = 1920x1080, 9:16 = 1080x1920, 1:1 = 1080x1080, Original = the
    source shape (long side at most 1920); 720 / 480 quality = the same shape smaller."""
    if ratio == "9:16":
        cw, ch = 1080, 1920
    elif ratio == "1:1":
        cw, ch = 1080, 1080
    elif ratio == "Original" and source_w > 0 and source_h > 0:
        scale = min(1.0, OUTPUT_LONG_SIDE / max(source_w, source_h))
        cw, ch = _even(source_w * scale), _even(source_h * scale)
    else:
        cw, ch = 1920, 1080
    k = quality_scale(quality)
    return (cw, ch) if k == 1.0 else (_even(cw * k), _even(ch * k))


def frame_layout(ratio: str, fill: str, source_w: int, source_h: int,
                 canvas: tuple[int, int] | None = None) -> dict[str, Any]:
    """Everything _visual_filters needs; `canvas` overrides the size (the preview draws smaller)."""
    ratio = ratio if ratio in OUTPUT_RATIOS else "16:9"
    cw, ch = canvas or output_canvas(ratio, source_w, source_h)
    return {"ratio": ratio, "fill": fill if fill in FRAME_FILLS else "blur",
            "cw": _even(cw), "ch": _even(ch), "sw": int(source_w or 0), "sh": int(source_h or 0)}


def _visual_filters(mirror_video: bool, zoom_factor: float,
                    layout: dict[str, Any] | None = None) -> tuple[str, float]:
    """Flip + zoom + placement on the output frame, as one filtergraph string.

    Crop (and any source already of the frame's shape) fills the frame and cuts the overflow —
    exactly the old 16:9 behaviour. Blur / black keep the whole picture visible, centred, with a
    blurred copy of it or black bars in the free room. Zoom always zooms the picture itself.
    """
    zoom = max(1.0, min(float(zoom_factor), 1.25))
    lay = layout or {"fill": "crop", "cw": 1920, "ch": 1080, "sw": 0, "sh": 0}
    cw, ch = int(lay["cw"]), int(lay["ch"])
    sw, sh = int(lay.get("sw") or 0) or cw, int(lay.get("sh") or 0) or ch
    head = "hflip," if mirror_video else ""
    if lay.get("fill") == "crop" or abs(sw / sh - cw / ch) < 0.01:
        fill_w, fill_h = max(cw, _even(cw * zoom)), max(ch, _even(ch * zoom))
        return (f"{head}scale={fill_w}:{fill_h}:force_original_aspect_ratio=increase,"
                f"crop={cw}:{ch},setsar=1,format=yuv420p"), zoom
    scale = min(cw / sw, ch / sh)
    pw, ph = min(cw, _even(sw * scale)), min(ch, _even(sh * scale))
    zw, zh = max(pw, _even(pw * zoom)), max(ph, _even(ph * zoom))
    ox, oy = _even((cw - pw) / 2.0) if cw > pw else 0, _even((ch - ph) / 2.0) if ch > ph else 0
    picture = f"scale={zw}:{zh},crop={pw}:{ph},setsar=1"
    if lay.get("fill") == "black":
        return f"{head}{picture},pad={cw}:{ch}:{ox}:{oy}:color=black,setsar=1,format=yuv420p", zoom
    bw, bh = _even(cw / 4.0), _even(ch / 4.0)  # the blurred copy is made small (fast), then scaled up
    luma = max(1, min(14, min(bw, bh) // 2 - 1))
    chroma = max(1, min(7, min(bw, bh) // 4 - 1))
    return (f"{head}split=2[vffg0][vfbg0];"
            f"[vfbg0]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"boxblur=luma_radius={luma}:luma_power=2:chroma_radius={chroma}:chroma_power=1,"
            f"scale={cw}:{ch},eq=brightness=-0.06:saturation=0.85,setsar=1[vfbg];"
            f"[vffg0]{picture}[vffg];"
            f"[vfbg][vffg]overlay={ox}:{oy},format=yuv420p"), zoom


BACKGROUND_GIF_NAMES = ("verticalBG_540x960.gif", "verticalBF2_540x960.gif")
ANIMATED_LOGO_GIF_NAME = "blur_mask.gif"


def resolve_animated_logo_gif(selection: Any = None) -> Path | None:
    """Resolve the one bundled animated watermark asset; never accept arbitrary paths."""
    name = Path(str(selection or ANIMATED_LOGO_GIF_NAME)).name
    if name != ANIMATED_LOGO_GIF_NAME:
        return None
    path = Path(__file__).resolve().parents[1] / "overlayPNG" / ANIMATED_LOGO_GIF_NAME
    return path if path.is_file() else None


def available_background_gifs() -> tuple[str, ...]:
    root = Path(__file__).resolve().parents[1] / "backgroundGIF"
    return tuple(name for name in BACKGROUND_GIF_NAMES if (root / name).is_file())


def resolve_background_gif(selection: Any) -> Path | None:
    """Resolve only bundled lightweight 9:16 GIF choices; arbitrary paths are rejected."""
    name = Path(str(selection or "")).name
    if name not in BACKGROUND_GIF_NAMES:
        return None
    path = Path(__file__).resolve().parents[1] / "backgroundGIF" / name
    return path if path.is_file() else None


def _background_foreground_rect(layout: dict[str, Any]) -> tuple[int, int, int, int]:
    """Return the fitted main-image rectangle (x, y, width, height) on the frame."""
    cw, ch = int(layout["cw"]), int(layout["ch"])
    sw = int(layout.get("sw") or 0) or cw
    sh = int(layout.get("sh") or 0) or ch
    if layout.get("fill") == "crop" or abs(sw / sh - cw / ch) < 0.01:
        return 0, 0, cw, ch
    scale = min(cw / sw, ch / sh)
    pw, ph = min(cw, _even(sw * scale)), min(ch, _even(sh * scale))
    ox = _even((cw - pw) / 2.0) if cw > pw else 0
    oy = _even((ch - ph) / 2.0) if ch > ph else 0
    return ox, oy, pw, ph


def _distributed_freeze_graph(
    source_duration: float,
    target_duration: float,
    slow_factor: float,
    freeze_duration: float,
    mirror_video: bool,
    zoom_factor: float,
    max_freeze_hold: float,
    layout: dict[str, Any] | None = None,
) -> tuple[str, str, dict[str, float]]:
    """Build a smooth-ish hybrid graph: moderate slow motion + distributed holds.

    Rather than one long frozen tail, the remaining hold time is spread over
    several positions inside the source segment.  Each hold clones the nearby
    frame for a short period, then motion continues.
    """
    import math

    max_hold = max(0.15, min(float(max_freeze_hold), 1.50))
    # Aim for <= max_hold per pause, but avoid pathological graph sizes.
    hold_count = max(1, int(math.ceil(freeze_duration / max_hold)))
    hold_count = min(24, hold_count)
    hold_each = freeze_duration / hold_count if hold_count else 0.0

    # Split source into equal pieces; hold after each piece (including the last).
    # This makes long extra duration less noticeable than one multi-second tail freeze.
    chunk_count = hold_count
    chunk_source = source_duration / chunk_count
    filters: list[str] = []
    split_labels = "".join(f"[src{i}]" for i in range(chunk_count))
    filters.append(f"[0:v]split={chunk_count}{split_labels}")
    out_labels: list[str] = []
    for i in range(chunk_count):
        a = i * chunk_source
        b = source_duration if i == chunk_count - 1 else (i + 1) * chunk_source
        src_len = b - a
        slowed_len = src_len * slow_factor
        target_len = slowed_len + hold_each
        label = f"[h{i}]"
        filters.append(
            f"[src{i}]trim=start={a:.6f}:end={b:.6f},"
            f"setpts={slow_factor:.9f}*(PTS-STARTPTS),fps=30,"
            f"tpad=stop_mode=clone:stop_duration={hold_each:.6f},"
            f"trim=duration={target_len:.6f},setpts=PTS-STARTPTS{label}"
        )
        out_labels.append(label)
    filters.append(f"{''.join(out_labels)}concat=n={chunk_count}:v=1:a=0[vhyb]")
    visual, zoom = _visual_filters(mirror_video, zoom_factor, layout)
    filters.append(f"[vhyb]{visual}[vout]")
    metrics = {
        "desired_factor": target_duration / source_duration,
        "applied_factor": slow_factor,
        "source_duration": source_duration,
        "target_duration": target_duration,
        "freeze_duration": freeze_duration,
        "freeze_count": float(hold_count),
        "freeze_each": hold_each,
        "hybrid_used": 1.0,
        "zoom_factor": zoom,
        "mirror_video": 1.0 if mirror_video else 0.0,
    }
    return ";".join(filters), "[vout]", metrics

def ffmpeg_encoders(ffmpeg: str) -> set[str]:
    result = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = (result.stdout or "") + "\n" + (result.stderr or "")
    encoders: set[str] = set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].startswith("V"):
            encoders.add(fields[1])
    return encoders


def render_video_part(
    ffmpeg: str,
    source: Path,
    output: Path,
    seg: dict[str, Any],
    target_duration: float,
    encoder: str,
    mirror_video: bool = True,
    zoom_factor: float = 1.05,
    max_video_speed: float = 1.25,
    max_video_slow: float = 1.35,
    smooth_freeze_fallback: bool = False,
    max_freeze_hold: float = 0.75,
    frame_count: int | None = None,
    layout: dict[str, Any] | None = None,
    quality: str = "1080",
) -> dict[str, float]:
    """frame_count (when given) locks the part to exactly that many 30 fps frames.
    layout (frame_layout) is the output ratio / fill; None = the original 16:9 fill.

    Without it each part rounds up to the next whole frame; over ~270 parts that
    added ~6 s, so the picture drifted behind the narration and -shortest cut the end.
    """
    source_duration = float(seg["video_end"]) - float(seg["video_start"])
    frame_lock = ["-frames:v", str(int(frame_count))] if frame_count and frame_count > 0 else []
    sync_vf, metrics = _sync_filter(
        source_duration,
        target_duration,
        max_video_speed=max_video_speed,
        max_video_slow=max_video_slow,
        smooth_freeze_fallback=smooth_freeze_fallback,
        max_freeze_hold=max_freeze_hold,
    )

    common_input = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{float(seg['video_start']):.6f}",
        "-t", f"{source_duration:.6f}",
        "-i", str(source), "-an",
    ]

    if metrics.get("hybrid_used", 0.0) >= 0.5:
        graph, out_label, metrics = _distributed_freeze_graph(
            source_duration=source_duration,
            target_duration=target_duration,
            slow_factor=float(metrics["applied_factor"]),
            freeze_duration=float(metrics["freeze_duration"]),
            mirror_video=mirror_video,
            zoom_factor=zoom_factor,
            max_freeze_hold=max_freeze_hold,
            layout=layout,
        )
        cmd = [
            *common_input,
            "-filter_complex", graph,
            "-map", out_label,
            *frame_lock,
            *_encoder_args(encoder, quality),
            "-movflags", "+faststart", str(output),
        ]
    else:
        visual, zoom = _visual_filters(mirror_video, zoom_factor, layout)
        vf = sync_vf + "," + visual
        if frame_lock:
            # Clone the last frame briefly so -frames:v can always be satisfied.
            vf += ",tpad=stop_mode=clone:stop_duration=0.5"
            metrics["frame_count"] = float(frame_count)
        metrics["zoom_factor"] = zoom
        metrics["mirror_video"] = 1.0 if mirror_video else 0.0
        cmd = [
            *common_input,
            "-vf", vf,
            *frame_lock,
            *_encoder_args(encoder, quality),
            "-movflags", "+faststart", str(output),
        ]

    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"Video segment render failed ({encoder}):\n{result.stderr[-4000:]}")
    return metrics

def concat_video_parts(ffmpeg: str, parts: list[Path], output: Path, work_dir: Path) -> None:
    list_file = work_dir / "video_parts.txt"
    list_file.write_text("\n".join(_concat_list_line(p) for p in parts) + "\n", encoding="utf-8")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", "-movflags", "+faststart", str(output)]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"Video concat failed:\n{result.stderr[-4000:]}")


def mux_audio(ffmpeg: str, video: Path, audio: Path, output: Path, volume_percent: int = 100) -> None:
    # Narration gain (100 = unchanged); the limiter keeps a raised voice from clipping.
    volume = [] if int(volume_percent) == 100 else [
        "-af", f"volume={int(volume_percent) / 100.0:.3f},alimiter=limit=0.95:level=disabled"]
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video), "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *volume, "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart", str(output),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"Final mux failed:\n{result.stderr[-4000:]}")


def extend_video_to_duration(ffmpeg: str, ffprobe: str, video: Path, output: Path,
                             target_duration: float, encoder: str, quality: str,
                             log: LogFn = _noop) -> Path:
    """Hold the last picture frame if a supplied audio layer is longer than the rendered program."""
    video = Path(video)
    current = probe_duration(ffprobe, video)
    target = max(0.0, float(target_duration))
    if target <= current + 0.025:
        return video
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    extra = target - current
    vf = (f"tpad=stop_mode=clone:stop_duration={extra:.6f},"
          f"trim=duration={target:.6f},setpts=PTS-STARTPTS")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
           "-vf", vf, "-an", *_encoder_args(encoder, quality), "-r", "30",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0 and encoder == "h264_nvenc":
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
               "-vf", vf, "-an", *_encoder_args("libx264", quality), "-r", "30",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0 or not output.is_file() or output.stat().st_size < 5000:
        raise RuntimeError(f"Video hold for packaged opening audio failed:\n{result.stderr[-3000:]}")
    _require_duration_match(target, probe_duration(ffprobe, output), label="Opening audio picture hold",
                            minimum_tolerance=0.12, relative_tolerance=0.0002)
    log(f"🖼️ Held final video frame for {extra:.2f}s so the supplied opening audio can finish naturally")
    return output



def _clamp01(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except Exception:
        return default


def _render_title_png(text: str, output: Path, font_path: str, font_size: int, max_width: int = 1500,
                      scale: float = 1.0) -> Path:
    """Render Myanmar title through shared Python Chromium renderer."""
    import sys
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    try:
        from services.text_overlay_service import make_video_title_png
    except Exception as exc:
        raise RuntimeError(
            f"Myanmar Chromium renderer import failed: services.text_overlay_service ({exc})"
        ) from exc

    text = str(text or "").strip()
    if not text:
        raise ValueError("Empty title")

    cfg = {
        "font_path": str(font_path or ""),
        "font_size": int(font_size),
        "max_width": int(max_width),
    }
    if scale < 0.999:   # 720p / 480p quality: the renderer's own pixel sizes, made for the 1080 frame, shrink too
        cfg.update({"panel_width": round(980 * scale), "video_title_panel_height": round(170 * scale),
                    "min_title_font_size": max(10, round(34 * scale)), "panel_radius": round(30 * scale),
                    "title_horizontal_padding": round(44 * scale), "title_vertical_padding": round(18 * scale),
                    "stroke_px": round(1.6 * scale, 2)})
    try:
        return make_video_title_png(text, output, cfg)
    except Exception as exc:
        raise RuntimeError(f"Myanmar Chromium title render failed: {exc}") from exc


def _render_extra_text_png(
    text: str,
    output: Path,
    font_size: int,
    background_alpha: float = 0.18,
    max_width: int = 1500,
    scale: float = 1.0,
) -> Path:
    """Render the draggable extra-text overlay with Unicode-safe Myanmar shaping.

    Extra text uses the same proven Chromium path as the main title, but keeps
    its own lighter panel, smaller font, and three-line allowance.  This helper
    intentionally lives beside ``_render_title_png`` so the production overlay
    pass cannot reference an editor-only or missing renderer.
    """
    import sys
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    try:
        from services.text_overlay_service import make_video_title_png
    except Exception as exc:
        raise RuntimeError(
            f"Myanmar Chromium renderer import failed: services.text_overlay_service ({exc})"
        ) from exc

    text = str(text or "").strip()
    if not text:
        raise ValueError("Empty extra text")

    k = min(1.0, max(0.2, float(scale)))           # 720p / 480p quality: every pixel size of the panel shrinks
    size = max(round(18 * k), min(int(font_size), 84))
    cfg = {
        "font_size": size,
        "min_title_font_size": max(round(16 * k), min(size, int(round(size * 0.62)))),
        "panel_width": max(round(320 * k), min(int(max_width), 1800)),
        "video_title_panel_height": max(round(110 * k), min(round(360 * k), int(round(size * 4.2)))),
        "max_title_lines": 3,
        "panel_bg_alpha": max(0.0, min(1.0, float(background_alpha))),
        "panel_radius": round(22 * k),
        "title_horizontal_padding": round(34 * k),
        "title_vertical_padding": round(14 * k),
        "stroke_px": round(1.4 * k, 2),
        "font_weight": 700,
    }
    try:
        return make_video_title_png(text, output, cfg)
    except Exception as exc:
        raise RuntimeError(f"Myanmar Chromium extra-text render failed: {exc}") from exc

BRAND_OVERLAY_OPACITY = 0.01


def _select_brand_overlay(
    frame_size: tuple[int, int], asset_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Choose the app's portrait/landscape full-frame PNG from the final canvas orientation."""
    fw, fh = int(frame_size[0] or 0), int(frame_size[1] or 0)
    aspect_key = "16_9" if fw >= fh else "9_16"  # square and wider canvases use the landscape artwork
    root = Path(asset_dir) if asset_dir is not None else Path(__file__).resolve().parents[1] / "overlayPNG"
    path = root / f"Neon Psychedelic Glitch Camouflage_{aspect_key}.png"
    return (path if path.is_file() else None), aspect_key


def _encoder_args(encoder: str, quality: str = "1080") -> list[str]:
    q = video_quality(quality)
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", *_NVENC_ARGS[q]]
    return ["-c:v", "libx264", *_X264_ARGS[q]]


def apply_production_overlays(
    ffmpeg: str,
    input_video: Path,
    output_video: Path,
    overlays: dict[str, Any] | None,
    encoder: str,
    work_dir: Path,
    log: LogFn = _noop,
    frame_size: tuple[int, int] = (1920, 1080),
    quality: str = "1080",
    layout: dict[str, Any] | None = None,
) -> Path:
    overlays = dict(overlays or {})
    k = quality_scale(quality)                 # text sizes are set on the 1080 frame
    fw, fh = int(frame_size[0]), int(frame_size[1])
    text_width = int(fw * 0.78)  # 1500 px on the 1920 frame
    boxes = [x for x in (overlays.get("blur_boxes") or []) if isinstance(x, dict)]
    logo_gif_boxes = [x for x in (overlays.get("logo_gif_boxes") or []) if isinstance(x, dict)]
    logo_gif_file = resolve_animated_logo_gif(overlays.get("_logo_gif_asset")) if logo_gif_boxes else None
    title_text = str(overlays.get("title_text") or "").strip()
    background_selection = str(overlays.get("_background_gif_path") or "").strip()
    background_gif_file = (
        resolve_background_gif(background_selection)
        if background_selection and layout and layout.get("ratio") == "9:16"
        else None
    )
    brand_overlay_file = Path(str(overlays.get("_brand_overlay_path") or "")).expanduser()
    if not str(overlays.get("_brand_overlay_path") or "").strip():
        brand_overlay_file, _brand_ratio = _select_brand_overlay((fw, fh))
    elif not brand_overlay_file.is_file():
        brand_overlay_file = None
    # V19: logo overlay is explicitly opt-in. Legacy callers without the flag keep
    # their old behavior; new UI sends logo_enabled on every run.
    logo_enabled = bool(overlays.get("logo_enabled", True))
    logo_path = str(overlays.get("logo_path") or "").strip() if logo_enabled else ""
    logo_file = Path(logo_path) if logo_path else None
    extra_text = str(overlays.get("extra_text") or "").strip()
    subtitle_track = overlays.get("_subtitle_png_track") or {}
    cc_reminder = overlays.get("_cc_reminder") or {}
    cc_reminder_path = Path(str(cc_reminder.get("path") or "")).expanduser() if cc_reminder.get("path") else None
    try:
        cc_start = max(0.0, float(cc_reminder.get("start_seconds", 0.0)))
        cc_end = max(0.0, float(cc_reminder.get("end_seconds", 0.0)))
    except (TypeError, ValueError):
        cc_start, cc_end = 0.0, 0.0
    if (cc_reminder_path is None or not cc_reminder_path.is_file() or cc_end <= cc_start):
        cc_reminder_path = None
    chapter_events = [item for item in (overlays.get("_chapter_title_events") or []) if isinstance(item, dict)]
    chapter_ass_file = write_chapter_title_ass(
        chapter_events, (fw, fh), Path(work_dir) / "chapter_titles.ass", quality_scale=k,
    ) if chapter_events else None
    if (not boxes and not logo_gif_file and not title_text and not extra_text and not subtitle_track and not background_gif_file
            and cc_reminder_path is None
            and chapter_ass_file is None
            and not (logo_file and logo_file.is_file()) and not brand_overlay_file):
        return input_video

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(input_video)]
    input_index = 1
    background_idx: int | None = None
    brand_idx: int | None = None
    title_file: Path | None = None
    title_idx: int | None = None
    logo_idx: int | None = None
    extra_file: Path | None = None
    extra_idx: int | None = None
    subtitle_idx: int | None = None
    logo_gif_idx: int | None = None
    cc_reminder_idx: int | None = None
    if background_gif_file:
        background_idx = input_index
        cmd += ["-stream_loop", "-1", "-i", str(background_gif_file)]
        input_index += 1
    if brand_overlay_file:
        brand_idx = input_index
        cmd += ["-i", str(brand_overlay_file)]
        input_index += 1
    if title_text:
        title_file = _render_title_png(
            title_text, work_dir / "title_overlay.png",
            str(overlays.get("title_font_path") or ""), max(10, round(int(overlays.get("title_font_size", 54)) * k)),
            max_width=text_width, scale=k,
        )
        title_idx = input_index
        cmd += ["-i", str(title_file)]
        input_index += 1
    if logo_file and logo_file.is_file():
        logo_idx = input_index
        cmd += ["-i", str(logo_file)]
        input_index += 1
    if extra_text:
        extra_file = _render_extra_text_png(
            extra_text,
            work_dir / "extra_text_overlay.png",
            max(10, round(int(overlays.get("extra_text_font_size", 42)) * k)),
            0.18,
            max_width=text_width, scale=k,
        )
        extra_idx = input_index
        cmd += ["-i", str(extra_file)]
        input_index += 1

    if subtitle_track:
        subtitle_idx = input_index
        cmd += ["-f", "concat", "-safe", "0", "-i", str(subtitle_track["timeline"])]
        input_index += 1
    if logo_gif_file:
        logo_gif_idx = input_index
        cmd += ["-stream_loop", "-1", "-i", str(logo_gif_file)]
        input_index += 1
    if cc_reminder_path is not None:
        cc_reminder_idx = input_index
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(cc_reminder_path)]
        input_index += 1

    graph: list[str] = []
    current = "[0:v]"
    if background_idx is not None and layout is not None:
        bx, by, bw, bh = _background_foreground_rect(layout)
        graph.append(
            f"[{background_idx}:v]fps=30,scale={fw}:{fh}:force_original_aspect_ratio=increase,"
            f"crop={fw}:{fh},setsar=1,format=rgba[gifbg]"
        )
        graph.append(f"[0:v]crop={bw}:{bh}:{bx}:{by},setsar=1[mainfg]")
        graph.append(f"[gifbg][mainfg]overlay={bx}:{by}:shortest=1:format=auto[vbackground]")
        current = "[vbackground]"
        log(f"🎞️ 9:16 animated background {background_gif_file.name} — looped behind video to its end")
    blur_strength = max(4, min(40, int(overlays.get("blur_strength", 18))))
    # yuv420p chroma planes are half-resolution. Letting FFmpeg inherit the
    # luma radius (for example 18) can exceed the chroma-plane limit (9) and
    # fail only at the final production overlay pass after all parts are done.
    chroma_blur_strength = min(9, blur_strength)
    for i, b in enumerate(boxes):
        x = min(fw - 8, int(round(_clamp01(b.get("x")) * fw)))
        y = min(fh - 8, int(round(_clamp01(b.get("y")) * fh)))
        w = int(round(_clamp01(b.get("w"), 0.1) * fw))
        h = int(round(_clamp01(b.get("h"), 0.1) * fh))
        w = max(8, min(w, fw - x)); h = max(8, min(h, fh - y))
        base = f"bbase{i}"; crop = f"bcrop{i}"; blur = f"bblur{i}"; out = f"bv{i}"
        graph.append(f"{current}split=2[{base}][{crop}]")
        graph.append(
            f"[{crop}]crop={w}:{h}:{x}:{y},"
            f"boxblur=luma_radius={blur_strength}:luma_power=2:"
            f"chroma_radius={chroma_blur_strength}:chroma_power=1[{blur}]"
        )
        graph.append(f"[{base}][{blur}]overlay={x}:{y}[{out}]")
        current = f"[{out}]"

    if brand_idx is not None:
        # These supplied assets already match the selected 16:9 / 9:16 orientation.
        # Crop-to-canvas also supports square and Original-sized renders without bars.
        graph.append(
            f"[{brand_idx}:v]scale={fw}:{fh}:force_original_aspect_ratio=increase,"
            f"crop={fw}:{fh},format=rgba,colorchannelmixer=aa={BRAND_OVERLAY_OPACITY:.3f}[brandpng]"
        )
        out = "vbrand"
        graph.append(
            f"{current}[brandpng]overlay=0:0:eof_action=repeat:repeatlast=1:shortest=0:format=auto[{out}]"
        )
        current = f"[{out}]"
        log(f"🧩 App brand image {brand_overlay_file.name} — {BRAND_OVERLAY_OPACITY:.0%} opacity, full video")

    if logo_gif_idx is not None and logo_gif_file is not None:
        gif_inputs = [f"[logo_gif_src{i}]" for i in range(len(logo_gif_boxes))]
        if len(gif_inputs) == 1:
            graph.append(f"[{logo_gif_idx}:v]null{gif_inputs[0]}")
        else:
            graph.append(f"[{logo_gif_idx}:v]split={len(gif_inputs)}" + "".join(gif_inputs))
        for i, box in enumerate(logo_gif_boxes):
            x = min(fw - 2, int(round(_clamp01(box.get("x")) * fw)))
            y = min(fh - 2, int(round(_clamp01(box.get("y")) * fh)))
            w = max(2, min(int(round(_clamp01(box.get("w"), 0.1) * fw)), fw - x))
            h = max(2, min(int(round(_clamp01(box.get("h"), 0.1) * fh)), fh - y))
            # Loop the GIF, scale it to the freely stretchable editor box, and
            # preserve any source alpha while compositing above the video. shortest=1
            # is important: the GIF loops forever, but the main video defines EOF.
            gif_label = f"logo_gif_scaled{i}"
            out = f"vlogo_gif{i}"
            graph.append(
                f"[logo_gif_src{i}]fps=30,scale={w}:{h}:flags=lanczos,format=rgba[{gif_label}]"
            )
            graph.append(
                f"{current}[{gif_label}]overlay={x}:{y}:eof_action=repeat:repeatlast=1:shortest=1:format=auto[{out}]"
            )
            current = f"[{out}]"
        log(f"🎞️ Animated watermark {logo_gif_file.name} — {len(logo_gif_boxes)} box(es), looped over full video")

    if title_idx is not None and title_file is not None:
        pos = overlays.get("title_position") or [0.5, 0.12]
        tx = _clamp01(pos[0] if len(pos) > 0 else 0.5, 0.5)
        ty = _clamp01(pos[1] if len(pos) > 1 else 0.12, 0.12)
        out = "vtitle"
        graph.append(f"{current}[{title_idx}:v]overlay=x='W*{tx:.6f}-w/2':y='H*{ty:.6f}-h/2':eof_action=repeat[{out}]")
        current = f"[{out}]"

    if logo_idx is not None:
        pos = overlays.get("logo_position") or [0.80, 0.06]
        lx = _clamp01(pos[0] if len(pos) > 0 else 0.80, 0.80)
        ly = _clamp01(pos[1] if len(pos) > 1 else 0.06, 0.06)
        lw = max(0.04, min(0.40, float(overlays.get("logo_width_fraction", 0.16))))
        lo = max(0.10, min(1.00, float(overlays.get("logo_opacity", 0.65))))
        graph.append(f"[{logo_idx}:v]scale={max(24, int(round(fw * lw)))}:-1[lg0]")
        if lo < 0.999:
            graph.append(f"[lg0]format=rgba,colorchannelmixer=aa={lo:.3f}[lg]")
        else:
            graph.append(f"[lg0]copy[lg]")
        out = "vlogo"
        graph.append(f"{current}[lg]overlay=x='W*{lx:.6f}':y='H*{ly:.6f}':eof_action=repeat[{out}]")
        current = f"[{out}]"

    if extra_idx is not None and extra_file is not None:
        pos = overlays.get("extra_text_position") or [0.50, 0.84]
        ex = _clamp01(pos[0] if len(pos) > 0 else 0.50, 0.50)
        ey = _clamp01(pos[1] if len(pos) > 1 else 0.84, 0.84)
        eo = max(0.10, min(1.00, float(overlays.get("extra_text_opacity", 0.65))))
        if eo < 0.999:
            graph.append(f"[{extra_idx}:v]format=rgba,colorchannelmixer=aa={eo:.3f}[etxt]")
        else:
            graph.append(f"[{extra_idx}:v]copy[etxt]")
        out = "vextra"
        graph.append(f"{current}[etxt]overlay=x='W*{ex:.6f}-w/2':y='H*{ey:.6f}-h/2':eof_action=repeat[{out}]")
        current = f"[{out}]"

    if subtitle_idx is not None:
        graph.append(f"{current}[{subtitle_idx}:v]overlay=x={subtitle_track['x']}:y={subtitle_track['y']}:"
                     "eof_action=repeat:format=auto[vsubtitle]")
        current = "[vsubtitle]"
    if chapter_ass_file is not None:
        ass_path = escape_filter_path(chapter_ass_file)
        graph.append(f"{current}ass=filename='{ass_path}'[vchapters]")
        current = "[vchapters]"
    if cc_reminder_idx is not None:
        enabled = f"between(t\\,{cc_start:.3f}\\,{cc_end:.3f})"
        graph.append(
            f"{current}[{cc_reminder_idx}:v]overlay=0:0:eof_action=pass:shortest=1:format=auto:"
            f"enable='{enabled}'[vccreminder]"
        )
        current = "[vccreminder]"
        log(f"🔤 Burmese CC reminder displayed from {cc_start:.1f}s to {cc_end:.1f}s; audio and sync unchanged")
    graph.append(f"{current}format=yuv420p[vout]")
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-an"] + _encoder_args(encoder, quality) + ["-movflags", "+faststart", str(output_video)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0 and encoder == "h264_nvenc":
        log("⚠️ Overlay NVENC failed — libx264 fallback")
        cmd2 = cmd[:]
        # Rebuild tail safely rather than trying to mutate codec options in-place.
        map_pos = cmd2.index("-map")
        prefix = cmd2[:map_pos] + ["-map", "[vout]", "-an"]
        cmd2 = prefix + _encoder_args("libx264", quality) + ["-movflags", "+faststart", str(output_video)]
        p = subprocess.run(cmd2, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0 or not output_video.is_file() or output_video.stat().st_size < 5000:
        raise RuntimeError("Production overlay render failed: " + p.stderr[-3000:])
    return output_video


@dataclass
class PipelinePaths:
    root: Path
    tts_parts: Path
    video_parts: Path
    work: Path
    checkpoint: Path
    voice: Path
    voice_raw: Path
    voice_with_bgm: Path
    voice_normalization_checkpoint: Path
    bgm_mix_checkpoint: Path
    synced_video_noaudio: Path
    decorated_video_noaudio: Path
    plan: Path
    final: Path


def make_paths(job_dir: Path) -> PipelinePaths:
    root = job_dir / "edge_tts_smart_sync"
    tts = root / "tts_parts"
    video = root / "video_parts"
    work = root / "work"
    for p in (root, tts, video, work):
        p.mkdir(parents=True, exist_ok=True)
    return PipelinePaths(
        root=root,
        tts_parts=tts,
        video_parts=video,
        work=work,
        checkpoint=root / "checkpoint.json",
        voice=root / "voice_edge_tts.wav",
        voice_raw=work / "voice_raw_concat.wav",
        voice_with_bgm=root / "voice_with_bgm.wav",
        voice_normalization_checkpoint=root / "voice_normalization_checkpoint.json",
        bgm_mix_checkpoint=root / "bgm_mix_checkpoint.json",
        synced_video_noaudio=work / "video_synced_noaudio.mp4",
        decorated_video_noaudio=work / "video_synced_decorated_noaudio.mp4",
        plan=root / "smart_sync_plan_edge_tts.json",
        final=root / "final_edge_tts_smart_sync.mp4",
    )


def select_tts_provider(voice: str, env_values: dict[str, Any]) -> str:
    """Resolve the Gemini narrator route: Google, OpenRouter, or the existing Edge fallback."""
    if not str(voice or "").startswith("gemini:"):
        return "edge_tts"

    selection = str(env_values.get("GEMINI_TTS_PROVIDER") or "auto").strip().lower()
    if selection not in {"auto", "google", "gemini", "openrouter"}:
        raise ValueError("GEMINI_TTS_PROVIDER must be auto, google, or openrouter.")

    google_key = bool(str(env_values.get("GEMINI_API_KEY") or "").strip()) or any(
        str(value or "").strip()
        for key, value in env_values.items()
        if str(key).startswith("GEMINI_IMAGE_PROJECT_") and str(key).endswith("_KEY")
    )
    openrouter_key = bool(
        str(env_values.get("OPENROUTER_API_KEY") or env_values.get("AI_API_KEY") or "").strip()
    )

    if selection == "openrouter":
        if not openrouter_key:
            raise ValueError("GEMINI_TTS_PROVIDER=openrouter requires OPENROUTER_API_KEY in the selected .env.")
        return "openrouter"
    if selection in {"google", "gemini"}:
        if not google_key:
            raise ValueError("GEMINI_TTS_PROVIDER=google requires GEMINI_API_KEY or a GEMINI_IMAGE_PROJECT_n_KEY.")
        return "gemini"
    if google_key:
        return "gemini"
    if openrouter_key:
        return "openrouter"
    return "edge_tts"


class EdgeSmartSync:
    def __init__(
        self,
        *,
        job_dir: str = "",
        source_path: str | None = None,
        plan_path: str | None = None,
        voice: str,
        edge_tts_rate: str = "+0%",
        edge_tts_pitch: str = "+0Hz",
        ffmpeg_path: str | None = None,
        ffprobe_path: str | None = None,
        max_video_speed: float = 1.25,
        max_video_slow: float = 1.35,
        mirror_video: bool = True,
        zoom_factor: float = 1.05,
        smooth_freeze_fallback: bool = False,
        max_freeze_hold: float = 0.75,
        render_final_video: bool = True,
        output_ratio: str = "16:9",
        frame_fill: str = "blur",
        background_gif: str = "None",
        video_quality: str = "1080",
        overlays: dict[str, Any] | None = None,
        log: LogFn = _noop,
        progress: Callable[[int, int, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        tts_fallback_prompt: Callable[[str, bool], str] | None = None,
    ) -> None:
        self.job_dir = Path(job_dir).resolve()
        self.source_path = Path(source_path).resolve() if source_path else (self.job_dir / "source.mp4")
        self.plan_path = Path(plan_path).resolve() if plan_path else (self.job_dir / "smart_sync_plan.json")
        self.voice = voice
        self.edge_tts_rate = str(edge_tts_rate or "+0%")
        self.edge_tts_pitch = str(edge_tts_pitch or "+0Hz")
        self.ffmpeg = resolve_binary(ffmpeg_path, "ffmpeg", [r"C:\ffmpeg\bin\ffmpeg.exe"])
        self.ffprobe = resolve_binary(ffprobe_path, "ffprobe", [r"C:\ffmpeg\bin\ffprobe.exe"])
        # Kept for backward config compatibility; exact Recap-style sync does
        # not clamp segment speed/slow when Auto Freeze is OFF.
        self.max_video_speed = max(1.0, float(max_video_speed))
        self.max_video_slow = max(1.0, float(max_video_slow))
        self.mirror_video = bool(mirror_video)
        self.zoom_factor = max(1.0, min(float(zoom_factor), 1.25))
        self.output_ratio = output_ratio if output_ratio in OUTPUT_RATIOS else "16:9"
        self.frame_fill = frame_fill if frame_fill in FRAME_FILLS else "blur"
        self.background_gif = str(background_gif or "None")
        self.video_quality = globals()["video_quality"](video_quality)
        self.smooth_freeze_fallback = bool(smooth_freeze_fallback)
        self.max_freeze_hold = max(0.15, min(float(max_freeze_hold), 1.50))
        self.render_final_video = bool(render_final_video)
        # Short pauses: see trim_edge_silence. Set by render_worker from the UI box.
        self.short_pauses = False
        self.overlays = dict(overlays or {})
        self.character_intro_events = []
        self.log = log
        self.progress = progress or (lambda a, b, c: None)
        self.should_stop = should_stop or (lambda: False)
        self.tts_fallback_prompt = tts_fallback_prompt

    def _checkpoint_load(self, paths: PipelinePaths) -> dict[str, Any]:
        if paths.checkpoint.is_file():
            try:
                data = load_json(paths.checkpoint)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"version": 1, "audio": {}, "video": {}}

    def _log_sync_check(self, paths: "PipelinePaths", segments: list[dict[str, Any]], checkpoint: dict[str, Any],
                        video_path: Path | None = None, audio_path: Path | None = None) -> None:
        """Automatic, language-independent sync report written to the run log.

        Narration is the clock; every video part is frame-locked to it. So if the
        concatenated picture and the narration track have the same length, every
        segment starts on its own narration line. Speed-capped/trimmed segments are
        listed only for information: trimming shortens footage, not the timeline.
        """
        try:
            video_len = probe_duration(self.ffprobe, video_path or paths.synced_video_noaudio)
            selected_audio = audio_path or paths.voice
            audio_len = probe_duration(self.ffprobe, selected_audio)
            diff = video_len - audio_len
            tolerance = max(0.5, audio_len * 0.0005)
            trimmed = 0
            for seg in segments:
                sync = ((checkpoint.get("video") or {}).get(segment_basename(seg)) or {}).get("sync") or {}
                if float(sync.get("applied_factor", 0.0) or 0.0) > float(sync.get("desired_factor", 0.0) or 0.0) + 1e-6:
                    trimmed += 1
            status = "✅ SYNC OK" if abs(diff) <= tolerance else "❌ SYNC DRIFT"
            self.log(
                f"{status}: picture={video_len:.2f}s · narration={audio_len:.2f}s · diff={diff:+.3f}s "
                f"| {len(segments)} segments, {trimmed} speed-capped ({self.max_video_speed:g}x) + footage trimmed"
            )
            _require_duration_match(audio_len, video_len, label="Final picture/audio",
                                    minimum_tolerance=0.5, relative_tolerance=0.0005)
        except Exception as exc:
            self.log(f"❌ Final picture/audio duration check failed; mux cancelled: {exc}")
            raise RuntimeError(f"Final picture/audio duration check failed; no MP4 was muxed: {exc}") from exc

    def run(self) -> dict[str, Any]:
        source = self.source_path
        plan_file = self.plan_path
        if not source.is_file():
            raise FileNotFoundError(f"Source video မတွေ့ပါ: {source}")
        if not plan_file.is_file():
            raise FileNotFoundError(f"smart_sync_plan.json မတွေ့ပါ: {plan_file}")

        plan = load_json(plan_file)
        segments = normalize_segments(plan)
        bgm_catalog = load_bgm_catalog(Path(__file__).resolve().parents[1])
        paths = make_paths(self.job_dir)
        checkpoint = self._checkpoint_load(paths)
        checkpoint.setdefault("audio", {})
        checkpoint.setdefault("video", {})
        opening_cfg = dict(plan.get("opening") or {})
        opening_value = str(getattr(self, "opening_video_path", "") or opening_cfg.get("asset_path") or "").strip()
        opening_audio_value = str(getattr(self, "opening_audio_path", "") or opening_cfg.get("audio_asset_path") or "").strip()
        opening_asset = Path(opening_value).expanduser() if opening_value else None
        opening_audio_asset = Path(opening_audio_value).expanduser() if opening_audio_value else None
        opening_requested = bool(opening_cfg.get("enabled", False))
        opening_enabled = opening_requested and opening_asset is not None and opening_asset.is_file()
        opening_enabled = opening_enabled and opening_audio_asset is not None and opening_audio_asset.is_file()
        if opening_requested and not opening_enabled:
            raise FileNotFoundError(
                "GMR opening is enabled but its silent video or separate Startaudio MP3 is unavailable. "
                f"Video={opening_value!r}; audio={opening_audio_value!r}"
            )
        try:
            natural_pause_seconds = max(0.0, min(10.0, float(opening_cfg.get("natural_pause_seconds") or 0.0)))
        except (TypeError, ValueError):
            natural_pause_seconds = 0.0
        opening_scene_duration = opening_leadin_seconds(opening_enabled, natural_pause_seconds)
        video_segments = segments
        opening_visual_duration = opening_scene_duration
        opening_prepared_audio = None
        if opening_enabled and opening_audio_asset is not None:
            opening_prepared_audio = prepare_opening_audio(
                self.ffmpeg, opening_audio_asset,
                opening_audio_asset.with_name("start_audio_24khz_stereo.wav"),
                sample_rate=24000, channels=2, log=self.log,
            )
        tts_segments = segments
        env_values: dict[str, Any] = {}
        try:
            from dotenv import dotenv_values
            env_file = str(getattr(self, "gemini_env_path", "") or "")
            if env_file and Path(env_file).is_file():
                env_values = dict(dotenv_values(env_file))
        except Exception:
            env_values = {}
        env_values.update(os.environ)
        openrouter_available = bool(
            str(env_values.get("OPENROUTER_API_KEY") or env_values.get("AI_API_KEY") or "").strip()
        )
        provider = select_tts_provider(self.voice, env_values)
        saved_fallback_provider = str(checkpoint.get("tts_fallback_provider") or "").strip().lower()
        if saved_fallback_provider in {"openrouter", "edge_tts"}:
            if saved_fallback_provider == "openrouter" and not openrouter_available:
                raise RuntimeError(
                    "This job was switched to OpenRouter TTS before it stopped, but OPENROUTER_API_KEY "
                    "is not available. Restore the key and Resume; successful audio segments are checkpointed."
                )
            provider = saved_fallback_provider
            saved_voice = str(checkpoint.get("voice") or "").strip()
            if saved_voice and (saved_fallback_provider == "edge_tts" or saved_voice.startswith("gemini:")):
                self.voice = saved_voice
            self.log(f"♻️ Resuming saved TTS fallback: {provider} | Voice: {self.voice}; completed clips will be reused")
        if provider == "edge_tts" and self.voice.startswith("gemini:"):
            self.voice = "my-MM-ThihaNeural"
        tts_label = "Gemini TTS" if provider == "gemini" else ("OpenRouter TTS" if provider == "openrouter" else "Edge TTS")
        checkpoint["engine"] = provider
        checkpoint["voice"] = self.voice

        self.log(f"📁 Job: {self.job_dir}")
        self.log(f"🧩 Timestamp segments: {len(segments)} (no synthetic opening TTS)" if opening_enabled
                 else f"🧩 Timestamp segments: {len(segments)}")
        self.log(f"🎙️ TTS: {tts_label} | Voice: {self.voice}"
                 + (" · one narrator for the whole video" if provider == "gemini" else ""))
        self.log(f"🎞️ Smart Sync: Exact Recap timing — distributed freeze fallback={'ON' if self.smooth_freeze_fallback else 'OFF'}")
        try:
            source_w, source_h = probe_video_size(self.ffprobe, source)
        except Exception as exc:  # only the frame shape depends on it: Original falls back to 16:9
            source_w, source_h = 0, 0
            self.log(f"⚠️ Video size not readable ({exc}); Original ratio falls back to 16:9")
        layout = frame_layout(self.output_ratio, self.frame_fill, source_w, source_h,
                              canvas=output_canvas(self.output_ratio, source_w, source_h, self.video_quality))
        self.log(f"🪞 Mirror={'ON' if self.mirror_video else 'OFF'} | Ratio={layout['ratio']} "
                 f"{layout['cw']}x{layout['ch']} ({layout['fill']}) from {source_w}x{source_h} | Zoom={self.zoom_factor:.3f}x"
                 f" | Quality={self.video_quality}p")

        quota_error_types: tuple[type[BaseException], ...] = ()
        if provider == "gemini":
            from gemini_tts import GeminiQuotaExhausted, GeminiTTSEngine
            quota_error_types = (GeminiQuotaExhausted,)
            engine = GeminiTTSEngine(ffmpeg=self.ffmpeg, work_dir=paths.work / "gemini_tts_temp",
                                     rate=self.edge_tts_rate, env_file=getattr(self, "gemini_env_path", ""),
                                     direction=getattr(self, "gemini_direction", ""), log=self.log)
            fingerprint_voice = engine.fingerprint(self.voice)
        elif provider == "openrouter":
            from openrouter_tts import OpenRouterTTSEngine
            engine = OpenRouterTTSEngine(ffmpeg=self.ffmpeg, work_dir=paths.work / "openrouter_tts_temp",
                                         rate=self.edge_tts_rate, env_file=getattr(self, "gemini_env_path", ""),
                                         direction=getattr(self, "gemini_direction", ""), log=self.log)
            fingerprint_voice = engine.fingerprint(self.voice)
        else:
            engine = EdgeTTSEngine(ffmpeg=self.ffmpeg, work_dir=paths.work / "edge_tts_temp",
                                   rate=self.edge_tts_rate, pitch=self.edge_tts_pitch, log=self.log)
            fingerprint_voice = self.voice + "|edge-tts-v1|rate=" + self.edge_tts_rate + "|pitch=" + self.edge_tts_pitch
        checkpoint["tts_provider"] = provider

        timing: list[dict[str, Any]] = []
        audio_parts: list[Path] = []
        cursor = 0.0
        short_pauses = bool(self.short_pauses)
        tts_total = 0.0

        # AUDIO: timestamp segment = master save unit. The user's engine may split
        # sentences internally, but only one deterministic WAV is kept per timestamp segment.
        for idx, seg in enumerate(tts_segments, 1):
            if self.should_stop():
                raise InterruptedError("STOP requested — လက်ရှိပြီးထားတာတွေ checkpoint ထဲသိမ်းထားပါတယ်။")
            base = segment_basename(seg)
            dst = paths.tts_parts / f"{base}.wav"
            cache_voice = fingerprint_voice
            fp = segment_fingerprint(seg, cache_voice)
            content_fp = segment_content_fingerprint(seg)
            rec = checkpoint["audio"].get(base, {})
            allow_cross_provider = bool(checkpoint.get("tts_fallback_provider"))
            reusable = audio_segment_cache_reusable(
                rec, dst, fp, content_fp,
                allow_cross_provider=allow_cross_provider,
            )
            reused_from: str | None = None
            if not reusable:
                cached_rec = find_audio_segment_cache_record(
                    checkpoint["audio"], fp, content_fp, allow_cross_provider=allow_cross_provider,
                )
                cached_file = Path(str(cached_rec.get("file") or "")) if cached_rec else None
                if cached_rec and cached_file and cached_file.is_file() and cached_file.resolve() != dst.resolve():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached_file, dst)
                    rec = dict(cached_rec)
                    reusable = audio_segment_cache_reusable(
                        rec, dst, fp, content_fp, allow_cross_provider=allow_cross_provider,
                    )
                    if reusable:
                        reused_from = cached_file.name
            if reusable:
                duration = probe_duration(self.ffprobe, dst)
                source_provider = str(rec.get("tts_provider") or "saved provider")
                if reused_from:
                    rec.update({
                        "fingerprint": fp, "content_fingerprint": content_fp, "file": str(dst),
                        "duration": round(duration, 3), "video_start": seg["video_start"],
                        "video_end": seg["video_end"], "text": seg["narration"],
                    })
                    checkpoint["audio"][base] = rec
                    atomic_write_json(paths.checkpoint, checkpoint)
                    self.log(f"♻️ [{idx}/{len(tts_segments)}] {base}.wav content-cache reuse from "
                             f"{reused_from} ({duration:.2f}s; {source_provider})")
                else:
                    self.log(f"♻️ [{idx}/{len(tts_segments)}] {base}.wav reuse ({duration:.2f}s; {source_provider})")
            else:
                self.progress(idx - 1, len(tts_segments), f"{tts_label} {idx}/{len(tts_segments)}")
                self.log(f"🗣️ [{idx}/{len(tts_segments)}] {base} generate via {tts_label}")
                speak = spoken_text(seg["narration"])
                try:
                    try:
                        produced = engine.generate_channel99_voice(speak, self.voice)
                    except quota_error_types as quota_exc:
                        if self.tts_fallback_prompt is None:
                            raise
                        self.log(f"⚠️ Gemini TTS quota exhausted at line {idx}/{len(tts_segments)}: {quota_exc}")
                        choice = str(self.tts_fallback_prompt(str(quota_exc), openrouter_available) or "cancel").strip().lower()
                        if choice == "openrouter":
                            if not openrouter_available:
                                raise RuntimeError("OpenRouter TTS needs OPENROUTER_API_KEY in the selected .env.") from quota_exc
                            from openrouter_tts import OpenRouterTTSEngine
                            engine = OpenRouterTTSEngine(
                                ffmpeg=self.ffmpeg, work_dir=paths.work / "openrouter_tts_temp",
                                rate=self.edge_tts_rate, env_file=getattr(self, "gemini_env_path", ""),
                                direction=getattr(self, "gemini_direction", ""), log=self.log,
                            )
                            provider = "openrouter"
                            tts_label = "OpenRouter TTS"
                            checkpoint["engine"] = "gemini+openrouter"
                        elif choice in {"edge", "edge_tts"}:
                            from gemini_tts import VOICES
                            gender = dict(VOICES).get(self.voice.removeprefix("gemini:"), "male")
                            self.voice = "my-MM-NilarNeural" if gender == "female" else "my-MM-ThihaNeural"
                            engine = EdgeTTSEngine(
                                ffmpeg=self.ffmpeg, work_dir=paths.work / "edge_tts_temp",
                                rate=self.edge_tts_rate, pitch=self.edge_tts_pitch, log=self.log,
                            )
                            provider = "edge_tts"
                            tts_label = "Edge TTS"
                            checkpoint["engine"] = "gemini+edge_tts"
                            checkpoint["voice"] = self.voice
                        else:
                            raise
                        fingerprint_voice = engine.fingerprint(self.voice) if provider == "openrouter" else (
                            self.voice + "|edge-tts-v1|rate=" + self.edge_tts_rate + "|pitch=" + self.edge_tts_pitch
                        )
                        cache_voice = fingerprint_voice
                        fp = segment_fingerprint(seg, cache_voice)
                        checkpoint["tts_provider"] = provider
                        checkpoint["tts_fallback_provider"] = provider
                        checkpoint["tts_fallback_segment"] = idx
                        atomic_write_json(paths.checkpoint, checkpoint)
                        self.log(f"➡️ Continuing remaining TTS segments with {tts_label}; translations and context are kept.")
                        produced = engine.generate_channel99_voice(speak, self.voice)
                    except Exception as first:
                        plain = without_english(speak)
                        if provider == "gemini" or is_edge_refused(first) or plain == speak or not any(ch.isalpha() for ch in plain):
                            raise
                        # A line mixing English and Burmese sometimes gets no audio at all (2026-10-12).
                        self.log(f"⚠️ [{idx}/{len(tts_segments)}] no audio — trying again without the English words "
                                 "(Edit Text can rewrite the line)")
                        produced = engine.generate_channel99_voice(plain, self.voice)
                    if not produced or not Path(produced).is_file():
                        raise RuntimeError("TTS output path မရပါ။")
                except Exception as exc:
                    if provider == "edge_tts":
                        if is_edge_refused(exc):  # the network, not the text: no Edit Text offer
                            raise RuntimeError(f"Edge TTS stopped at line {idx}/{len(tts_segments)}.\n\n{exc}") from exc
                    # "FAILED at segment N" lets the app open Edit Text on that line.
                    if provider == "gemini":
                        raise RuntimeError(f"Gemini TTS stopped at line {idx}/{len(tts_segments)} ({base}).\n\n{exc}") from exc
                    if provider == "openrouter":
                        raise RuntimeError(f"OpenRouter TTS FAILED at segment {idx} ({base}): {exc}\n\n"
                                           f"Text: {seg['narration'][:200]}") from exc
                    raise RuntimeError(f"Edge TTS FAILED at segment {idx} ({base}): {exc}\n\n"
                                       f"Text: {seg['narration'][:200]}") from exc
                produced_path = Path(produced).resolve()
                duration = replace_audio_atomically(produced_path, dst, self.ffprobe)
                if provider == "edge_tts":           # Gemini clips stay in the job's cache (a stopped run goes on)
                    produced_path.unlink(missing_ok=True)
                checkpoint["audio"][base] = {
                    "fingerprint": fp,
                    "content_fingerprint": content_fp,
                    "file": str(dst),
                    "duration": round(duration, 3),
                    "video_start": seg["video_start"],
                    "video_end": seg["video_end"],
                    "text": seg["narration"],
                    "tts_provider": provider,
                    "tts_voice": self.voice,
                }
                atomic_write_json(paths.checkpoint, checkpoint)
                self.log(f"✅ {base}.wav = {duration:.2f}s")

            part = dst
            tts_total += duration
            if short_pauses:
                window = float(seg["video_end"]) - float(seg["video_start"])
                part, duration = trim_edge_silence(dst, paths.tts_parts.parent / "tts_parts_short" / dst.name,
                                                   min_duration=window / self.max_video_speed)
            if idx == 1 and opening_enabled:
                lead_in = write_silence_wav(
                    paths.work / "gmr_opening_silence_leadin.wav", opening_scene_duration, part,
                )
                audio_parts.append(lead_in)
                cursor += opening_scene_duration
                self.log(f"⏳ Packaged opening starts at 0.00s; first retained narration begins at "
                         f"{opening_scene_duration:.2f}s ({OPENING_DURATION_SECONDS:.2f}s opening + "
                         f"{natural_pause_seconds:.2f}s natural pause).")
            start = cursor
            end = cursor + duration
            timing.append({
                "segment_id": seg["segment_id"],
                "source_index": seg["source_index"],
                "source_unit_id": seg.get("source_unit_id"),
                "video_start": seg["video_start"],
                "video_end": seg["video_end"],
                "audio_start": round(start, 3),
                "audio_end": round(end, 3),
                "audio_duration": round(duration, 3),
                "text": str(seg.get("display_text") or seg["narration"]),
                "narration": seg["narration"],
                "is_opening": False,
                "audio_file": str(part),
            })
            cursor = end
            audio_parts.append(part)
            self.progress(idx, len(tts_segments), f"Audio {idx}/{len(tts_segments)}")

        if short_pauses:
            self.log(f"✂️ Short pauses: Edge TTS silence trimmed · voice {tts_total / 60:.1f} → {cursor / 60:.1f} min "
                     f"(~0.25 s between lines; picture never cut for it)")
        self.log("🔗 Timestamp audio parts concat...")
        concat_audio(self.ffmpeg, audio_parts, paths.voice_raw, paths.work, log=self.log)
        raw_audio_duration = probe_duration(self.ffprobe, paths.voice_raw)
        concat_tolerance = _require_duration_match(
            cursor, raw_audio_duration, label="Audio concat", minimum_tolerance=0.2, relative_tolerance=0.0002,
        )
        self.log(f"✅ Audio concat duration verified: {raw_audio_duration:.2f}s matches the TTS timeline")
        normalization_inputs = []
        for seg, item in zip(tts_segments, timing):
            audio_file = Path(str(item.get("audio_file") or ""))
            try:
                stat = audio_file.stat()
                file_state = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            except OSError:
                file_state = {"missing": True}
            base = segment_basename(seg)
            normalization_inputs.append({
                "segment": base,
                "tts_fingerprint": (checkpoint.get("audio", {}).get(base) or {}).get("fingerprint"),
                "duration": round(float(item.get("audio_duration", 0.0)), 3),
                "file_state": file_state,
            })
        normalization_payload = {
            "version": VOICE_PROCESS_VERSION,
            "voice_eq_profile": VOICE_EQ_PROFILE,
            "target_lufs": VOICE_TARGET_LUFS,
            "true_peak_ceiling_dbtp": VOICE_TRUE_PEAK_CEILING_DBTP,
            "onset_excess_threshold_db": VOICE_ONSET_EXCESS_THRESHOLD_DB,
            "onset_max_reduction_db": VOICE_ONSET_MAX_REDUCTION_DB,
            "short_pauses": short_pauses,
            "opening_silence_leadin_seconds": round(opening_scene_duration, 3),
            "inputs": normalization_inputs,
        }
        normalization_fingerprint = hashlib.sha256(
            json.dumps(normalization_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        normalization_metrics = normalize_voice_audio(
            self.ffmpeg,
            paths.voice_raw,
            paths.voice,
            timing=timing,
            work_dir=paths.work / "audio_postprocess",
            checkpoint_path=paths.voice_normalization_checkpoint,
            source_fingerprint=normalization_fingerprint,
            log=self.log,
        )
        final_audio_duration = probe_duration(self.ffprobe, paths.voice)
        _require_duration_match(cursor, final_audio_duration, label="Mastered narration",
                                minimum_tolerance=concat_tolerance, relative_tolerance=0.0002)
        self.log(f"✅ Normalized narration {paths.voice.name} = {final_audio_duration:.2f}s")
        opening_audio_duration = probe_duration(self.ffprobe, opening_prepared_audio) if opening_enabled else 0.0
        bgm_start_floor = max(opening_bgm_start_floor(opening_audio_duration), opening_scene_duration) if opening_enabled else 0.0
        if opening_enabled:
            self.log(f"🎼 Packaged opening MP3={opening_audio_duration:.2f}s; AI-selected BGM is deferred until "
                     f"{bgm_start_floor:.2f}s or later (10s floor + 1.5s after the MP3 tail)")

        plan_bgm_fingerprint = str(plan.get("bgm_library_fingerprint") or "")
        current_bgm_fingerprint = str(bgm_catalog.get("fingerprint") or "")
        source_bgm_cues = list(plan.get("bgm_cues") or [])
        if plan_bgm_fingerprint != current_bgm_fingerprint:
            self.log("⚠️ BGM library changed since planning; skip stale cue IDs for this render")
            source_bgm_cues = []
        audio_bgm_cues: list[dict[str, Any]] = []
        for cue in source_bgm_cues:
            if not isinstance(cue, dict):
                continue
            try:
                source_start = float(cue.get("source_start_s", 0.0))
                source_end = float(cue.get("source_end_s", source_start))
            except (TypeError, ValueError):
                continue
            audio_start = map_video_time_to_audio_time(source_start, timing)
            audio_end = map_video_time_to_audio_time(source_end, timing)
            audio_start = max(bgm_start_floor, max(0.0, min(final_audio_duration, audio_start)))
            audio_end = max(0.0, min(final_audio_duration, audio_end))
            if audio_end - audio_start < 0.35:
                continue
            audio_bgm_cues.append({
                **cue,
                "audio_start_s": round(audio_start, 3),
                "audio_end_s": round(audio_end, 3),
            })
        audio_for_mux = paths.voice
        bgm_mix_metrics = None
        if audio_bgm_cues:
            bgm_mix_payload = {
                "version": BGM_MIX_VERSION,
                "voice_normalization_fingerprint": normalization_fingerprint,
                "library_fingerprint": current_bgm_fingerprint,
                "cues": audio_bgm_cues,
                "duration": round(final_audio_duration, 3),
                "target_music_lufs": BGM_TARGET_LUFS,
                "transition_gap_seconds": 0.35,
                "fade_seconds": 1.2,
                "opening_audio_layer_version": OPENING_AUDIO_LAYER_VERSION if opening_enabled else "none",
                "opening_audio_prep_version": OPENING_AUDIO_PREP_VERSION if opening_enabled else "none",
                "opening_bgm_not_before_seconds": round(bgm_start_floor, 3),
            }
            bgm_mix_fingerprint = hashlib.sha256(
                json.dumps(bgm_mix_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            bgm_mix_metrics = mix_voice_with_bgm(
                self.ffmpeg,
                paths.voice,
                audio_bgm_cues,
                bgm_catalog,
                paths.voice_with_bgm,
                work_dir=paths.work / "bgm_mix",
                checkpoint_path=paths.bgm_mix_checkpoint,
                source_fingerprint=bgm_mix_fingerprint,
                duration_seconds=final_audio_duration,
                log=self.log,
            )
            if bgm_mix_metrics is not None:
                audio_for_mux = paths.voice_with_bgm

        opening_audio_layer = None
        if opening_enabled and opening_prepared_audio is not None:
            base_duration = probe_duration(self.ffprobe, audio_for_mux)
            audio_for_mux = mix_opening_audio_layer(
                self.ffmpeg, audio_for_mux, opening_prepared_audio,
                paths.work / "program_audio_with_startaudio.wav",
                program_volume_percent=int(getattr(self, "voice_volume_percent", 100) or 100), log=self.log,
            )
            final_audio_duration = probe_duration(self.ffprobe, audio_for_mux)
            expected_mixed_duration = max(base_duration, opening_audio_duration)
            _require_duration_match(expected_mixed_duration, final_audio_duration,
                                    label="Packaged opening audio layer", minimum_tolerance=0.15,
                                    relative_tolerance=0.0002)
            opening_audio_layer = {
                "enabled": True,
                "source_asset": str(opening_audio_asset),
                "prepared_asset": str(opening_prepared_audio),
                "duration_seconds": round(opening_audio_duration, 3),
                "start_seconds": 0.0,
                "asset_gain_automation": "none",
                "additional_fade_or_duck": False,
                "summed_mix_peak_ceiling_dbfs": -1.0,
                "narration_gain_percent": int(getattr(self, "voice_volume_percent", 100) or 100),
                "layer_version": OPENING_AUDIO_LAYER_VERSION,
                "prep_version": OPENING_AUDIO_PREP_VERSION,
                "continues_under_story_seconds": round(max(0.0, min(opening_audio_duration, final_audio_duration)
                                                               - opening_scene_duration), 3),
            }
        else:
            opening_audio_layer = {"enabled": False}

        story_timing = timing
        sync_segments = [
            {
                "video_start": video_seg["video_start"],
                "video_end": video_seg["video_end"],
                "audio_start": item["audio_start"],
                "audio_end": item["audio_end"],
            }
            for video_seg, item in zip(video_segments, story_timing)
        ]
        metadata_draft = dict(plan.get("youtube_metadata") or {})
        metadata_path = self.job_dir / "youtube_metadata.json"
        editable_metadata = {}
        if metadata_path.is_file():
            try:
                editable_metadata = load_json(metadata_path)
            except Exception as exc:
                self.log(f"⚠️ Existing YouTube metadata edits could not be read; using the AI draft ({exc})")
        metadata_source = dict(metadata_draft)
        unreviewed_fallback = (
            editable_metadata.get("fallback_review_acknowledged") is not True
            and (editable_metadata.get("generation_status") == "fallback_review_required"
                 or is_generic_fallback_metadata(editable_metadata))
        )
        if unreviewed_fallback:
            self.log("⚠️ Ignoring unreviewed generic fallback copy on resume; using the fresh planner result instead")
        fallback_copy_fields = {"title", "description_body", "tags", "hashtags", "thumbnail_hook"}
        for field in ("title", "description_body", "tags", "hashtags", "thumbnail_hook",
                      "excluded_movie_titles", "thumbnail_path", "thumbnail_source",
                      "thumbnail_frame_timestamp", "thumbnail_logo_path", "category_id",
                      "thumbnail_zoom_percent", "thumbnail_source_frame_path", "thumbnail_zoom_frame_path",
                      "idempotency_key", "review_fields", "fallback_review_acknowledged"):
            if unreviewed_fallback and field in fallback_copy_fields:
                continue
            if field in editable_metadata:
                metadata_source[field] = editable_metadata[field]
        if not unreviewed_fallback:
            metadata_source = merge_reviewed_localizations(metadata_source, editable_metadata)
        saved_chapters = editable_metadata.get("chapters")
        if isinstance(saved_chapters, list) and has_duplicate_chapter_titles(saved_chapters):
            self.log("⚠️ Ignoring saved chapter edits with repeated titles; using the fresh unique planner chapters")
            saved_chapters = None
        requested_chapters = (
            saved_chapters
            if not unreviewed_fallback and isinstance(saved_chapters, list)
            else metadata_draft.get("chapters", [])
        )
        final_chapters, chapter_title_events = map_chapters_to_timing(
            list(metadata_draft.get("chapters") or []), timing,
            edited_chapters=list(requested_chapters or []),
        )
        if len(final_chapters) >= 3:
            self.log(f"📚 YouTube chapters: {len(final_chapters)} semantic boundaries mapped to final narration timestamps")
        else:
            self.log("⚠️ Final audio is too short or boundaries are too close for valid YouTube chapters; no chapter links are exported")
        out_plan = dict(plan)
        out_plan["segments"] = [dict(seg) for seg in plan.get("segments", [])]
        if opening_enabled and isinstance(out_plan.get("opening"), dict):
            out_plan["opening"] = {
                **out_plan["opening"],
                "natural_pause_seconds": round(natural_pause_seconds, 3),
                "scene_duration_seconds": round(opening_scene_duration, 3),
                "first_story_tts_start_seconds": round(opening_scene_duration, 3),
            }
        out_plan["tts_provider"] = provider
        out_plan["tts_voice"] = self.voice
        out_plan["actual_audio_duration"] = round(final_audio_duration, 3)
        out_plan["narration_normalization"] = normalization_metrics
        out_plan["bgm_audio_cues"] = audio_bgm_cues
        out_plan["audio_mix"] = {
            "audio_file": str(audio_for_mux),
            "bgm_enabled": bgm_mix_metrics is not None,
            "bgm_metrics": bgm_mix_metrics,
            "bgm_library_fingerprint": current_bgm_fingerprint,
            "opening_audio_layer": opening_audio_layer,
        }
        out_plan["tts_timing_segments"] = timing
        out_plan["opening_timing"] = ({
            "video_start": 0.0,
            "video_end": round(opening_scene_duration, 3),
            "audio_start": 0.0,
            "audio_end": round(min(opening_audio_duration, final_audio_duration), 3),
            "opening_video_asset": str(opening_asset),
            "opening_audio_asset": str(opening_audio_asset),
            "opening_prepared_audio": str(opening_prepared_audio) if opening_prepared_audio else "",
            "visual_seconds": OPENING_DURATION_SECONDS,
            "natural_pause_seconds": round(natural_pause_seconds, 3),
            "first_story_tts_start": round(opening_scene_duration, 3),
        } if opening_enabled else None)
        out_plan["sync_segments"] = sync_segments
        out_plan["subtitle_segments"] = [
            {"start": item["audio_start"], "end": item["audio_end"], "text": item["text"]}
            for item in timing
        ]
        out_plan["youtube_chapters"] = final_chapters
        out_plan["youtube_metadata_status"] = metadata_source.get("generation_status", "ai_generated")
        out_plan["production_overlays"] = self.overlays
        atomic_write_json(paths.plan, out_plan)

        if not self.render_final_video:
            self.log("✅ Audio + Smart Sync plan READY (final video render skipped).")
            return {
                "audio": str(audio_for_mux),
                "plan": str(paths.plan),
                "final": None,
                "segments": len(timing),
            }

        self.log("🎬 Smart Sync video parts render စမယ်...")
        encoders = ffmpeg_encoders(self.ffmpeg)
        preferred = "h264_nvenc" if "h264_nvenc" in encoders else "libx264"
        remembered = str(checkpoint.get("selected_encoder") or "")
        encoder = remembered if remembered in {"h264_nvenc", "libx264"} else preferred
        video_parts: list[Path] = []
        # Cumulative frame lock: each part gets round(audio_end*30) - frames_so_far
        # frames, so video never drifts more than half a frame from the narration.
        audio_cursor = 0.0
        frames_done = 0

        video_timing = timing
        for idx, (seg, item) in enumerate(zip(video_segments, video_timing), 1):
            if self.should_stop():
                raise InterruptedError("STOP requested — video parts checkpoint ထဲကနေ Resume လုပ်နိုင်ပါတယ်။")
            base = segment_basename(seg)
            dst = paths.video_parts / f"{base}.mp4"
            target = float(item["audio_duration"])
            audio_cursor += target
            frame_count = max(1, int(round(audio_cursor * 30)) - frames_done)
            frames_done += frame_count
            vfp_raw = json.dumps({
                "frame_count": frame_count,
                "source": str(source.resolve()),
                "source_mtime": source.stat().st_mtime_ns,
                "start": seg["video_start"], "end": seg["video_end"],
                "target": target, "sync_mode": "hybrid_recap_distributed_freeze",
                "max_speed": self.max_video_speed, "max_slow": self.max_video_slow,
                "smooth_freeze": self.smooth_freeze_fallback, "max_freeze_hold": self.max_freeze_hold,
                "mirror": self.mirror_video, "zoom": self.zoom_factor, "encoder": encoder,
                "frame": [layout["ratio"], layout["fill"], layout["cw"], layout["ch"]],
                # only a non-1080 quality is part of the key: parts made before the setting are reused
                **({"quality": self.video_quality} if self.video_quality != "1080" else {}),
            }, sort_keys=True).encode()
            vfp = hashlib.sha256(vfp_raw).hexdigest()
            rec = checkpoint["video"].get(base, {})
            reusable = rec.get("fingerprint") == vfp and dst.is_file() and dst.stat().st_size > 5000
            if reusable:
                self.log(f"♻️ VIDEO [{idx}/{len(segments)}] {base}.mp4 reuse")
            else:
                self.progress(idx - 1, len(segments), f"Smart Sync video {idx}/{len(segments)}")
                self.log(f"🎞️ VIDEO [{idx}/{len(segments)}] {base} → {target:.2f}s")
                try:
                    metrics = render_video_part(
                        self.ffmpeg, source, dst, seg, target, encoder,
                        self.mirror_video, self.zoom_factor,
                        self.max_video_speed, self.max_video_slow,
                        self.smooth_freeze_fallback, self.max_freeze_hold,
                        frame_count=frame_count, layout=layout, quality=self.video_quality,
                    )
                except Exception:
                    # Only on the first non-reused part, allow global NVENC -> CPU fallback.
                    if encoder == "h264_nvenc" and not video_parts:
                        self.log("⚠️ NVENC မရပါ — libx264 CPU encoder ကို fallback လုပ်မယ်။")
                        encoder = "libx264"
                        # Encoder changed, invalidate any video checkpoint rows to avoid mixed codecs.
                        checkpoint["video"] = {}
                        for old in paths.video_parts.glob("*.mp4"):
                            old.unlink(missing_ok=True)
                        metrics = render_video_part(
                            self.ffmpeg, source, dst, seg, target, encoder,
                            self.mirror_video, self.zoom_factor,
                            self.max_video_speed, self.max_video_slow,
                            self.smooth_freeze_fallback, self.max_freeze_hold,
                            frame_count=frame_count, layout=layout, quality=self.video_quality,
                        )
                        # Recompute fingerprint with CPU encoder.
                        vfp_raw = json.dumps({
                            "frame_count": frame_count,
                            "source": str(source.resolve()),
                            "source_mtime": source.stat().st_mtime_ns,
                            "start": seg["video_start"], "end": seg["video_end"],
                            "target": target, "sync_mode": "hybrid_recap_distributed_freeze",
                            "max_speed": self.max_video_speed, "max_slow": self.max_video_slow,
                            "smooth_freeze": self.smooth_freeze_fallback, "max_freeze_hold": self.max_freeze_hold,
                            "mirror": self.mirror_video, "zoom": self.zoom_factor, "encoder": encoder,
                            "frame": [layout["ratio"], layout["fill"], layout["cw"], layout["ch"]],
                            **({"quality": self.video_quality} if self.video_quality != "1080" else {}),
                        }, sort_keys=True).encode()
                        vfp = hashlib.sha256(vfp_raw).hexdigest()
                    else:
                        raise
                if metrics.get("hybrid_used", 0.0) >= 0.5:
                    self.log(
                        f"   ↳ Hybrid: slow {metrics['applied_factor']:.3f}x + "
                        f"{int(metrics.get('freeze_count', 0))} short holds "
                        f"({metrics.get('freeze_duration', 0.0):.2f}s total)"
                    )
                checkpoint["video"][base] = {
                    "fingerprint": vfp,
                    "file": str(dst),
                    "target_duration": round(target, 3),
                    "encoder": encoder,
                    "sync": {k: round(v, 6) for k, v in metrics.items()},
                }
                checkpoint["selected_encoder"] = encoder
                atomic_write_json(paths.checkpoint, checkpoint)
            video_parts.append(dst)
            self.progress(idx, len(segments), f"Video {idx}/{len(segments)}")

        self.log("🔗 Smart Sync video parts concat...")
        concat_video_parts(self.ffmpeg, video_parts, paths.synced_video_noaudio, paths.work)
        video_for_mux = paths.synced_video_noaudio
        if opening_enabled and opening_asset is not None:
            intro_video = render_opening_video(
                self.ffmpeg, opening_asset, paths.work / "gmr_opening_video.mp4",
                opening_visual_duration, (layout["cw"], layout["ch"]), encoder,
                _encoder_args(encoder, self.video_quality), fill_mode=layout["fill"], log=self.log,
            )
            video_for_mux = concat_opening_and_story(
                self.ffmpeg, intro_video, paths.synced_video_noaudio,
                paths.work / "video_synced_with_opening_noaudio.mp4",
                _encoder_args(encoder, self.video_quality), log=self.log,
            )
            out_plan["opening_video"] = {
                "enabled": True, "asset": str(opening_asset),
                "duration_seconds": round(opening_visual_duration, 3),
                "visual_seconds": round(OPENING_DURATION_SECONDS, 3),
                "scene_duration_seconds": round(opening_scene_duration, 3),
                "natural_pause_seconds": round(natural_pause_seconds, 3),
                "first_story_tts_start_seconds": round(opening_scene_duration, 3),
                "audio_asset": str(opening_audio_asset),
                "prepared_audio_asset": str(opening_prepared_audio) if opening_prepared_audio else "",
                "audio_track_seconds": round(opening_audio_duration, 3),
                "audio_continues_under_story": opening_audio_duration > opening_scene_duration,
                "ai_bgm_not_before_seconds": round(bgm_start_floor, 3),
                "replacement_source_intro_seconds": float(opening_cfg.get("cut_source_seconds") or 0.0),
                "source_resume_seconds": float(opening_cfg.get("resume_source_seconds") or 0.0),
                "removed_source_ids": list(opening_cfg.get("removed_source_ids") or []),
                "retained_movie_intro_ids": list(opening_cfg.get("movie_intro_ids") or []),
                "story_picture_source_timestamps_preserved": True,
            }
        else:
            out_plan["opening_video"] = {"enabled": False}
        if final_audio_duration > probe_duration(self.ffprobe, video_for_mux) + 0.025:
            video_for_mux = extend_video_to_duration(
                self.ffmpeg, self.ffprobe, video_for_mux,
                paths.work / "video_held_for_opening_audio.mp4", final_audio_duration,
                encoder, self.video_quality, self.log,
            )
        self._log_sync_check(paths, video_segments, checkpoint, video_path=video_for_mux, audio_path=audio_for_mux)
        render_overlays = dict(self.overlays)
        render_overlays["_chapter_title_events"] = chapter_title_events
        reminder_window = cc_reminder_window(
            final_audio_duration, opening_enabled=opening_enabled,
        )
        if reminder_window is not None:
            cc_reminder_start, cc_reminder_end = reminder_window
            from services.text_overlay_service import make_cc_reminder_png
            cc_reminder_png = make_cc_reminder_png(
                paths.work / "burmese_cc_reminder.png", (layout["cw"], layout["ch"]),
            )
            render_overlays["_cc_reminder"] = {
                "path": str(cc_reminder_png),
                "start_seconds": cc_reminder_start,
                "end_seconds": cc_reminder_end,
                "text": "စာတန်းထိုးဖြင့် ကြည့်ရန် CC ကိုနှိပ်ပါ",
            }
            out_plan["cc_reminder"] = {
                "enabled": True,
                "asset": str(cc_reminder_png),
                "text": "စာတန်းထိုးဖြင့် ကြည့်ရန် CC ကိုနှိပ်ပါ",
                "start_seconds": round(cc_reminder_start, 3),
                "end_seconds": round(cc_reminder_end, 3),
                "audio_changed": False,
            }
            self.log(f"🔤 CC reminder overlay on the existing video ({cc_reminder_start:.1f}–{cc_reminder_end:.1f}s); timeline and audio unchanged")
        else:
            render_overlays.pop("_cc_reminder", None)
            out_plan["cc_reminder"] = {"enabled": False, "reason": "packaged opening is not enabled"}
        background_gif_path = (
            resolve_background_gif(self.background_gif)
            if layout.get("ratio") == "9:16" else None
        )
        if background_gif_path:
            render_overlays["_background_gif_path"] = str(background_gif_path)
            out_plan["animated_background"] = {
                "enabled": True,
                "asset": str(background_gif_path),
                "canvas": [layout["cw"], layout["ch"]],
                "looped_to_video_end": True,
                "composition": "behind_fitted_main_video",
            }
            atomic_write_json(paths.plan, out_plan)
            self.log(f"🎞️ Selected 9:16 GIF background: {background_gif_path.name}")
        else:
            out_plan["animated_background"] = {"enabled": False}
            atomic_write_json(paths.plan, out_plan)
        brand_overlay_path, brand_overlay_ratio = _select_brand_overlay((layout["cw"], layout["ch"]))
        if brand_overlay_path:
            render_overlays["_brand_overlay_path"] = str(brand_overlay_path)
            out_plan["brand_overlay"] = {
                "enabled": True,
                "asset": str(brand_overlay_path),
                "asset_ratio": brand_overlay_ratio.replace("_", ":"),
                "frame_size": [layout["cw"], layout["ch"]],
                "opacity": BRAND_OVERLAY_OPACITY,
                "duration": "full_video",
            }
            atomic_write_json(paths.plan, out_plan)
        else:
            out_plan["brand_overlay"] = {"enabled": False, "reason": "matching PNG not found in overlayPNG"}
        logo_gif_boxes = [x for x in (render_overlays.get("logo_gif_boxes") or []) if isinstance(x, dict)]
        logo_gif_path = resolve_animated_logo_gif() if logo_gif_boxes else None
        if logo_gif_path:
            render_overlays["_logo_gif_asset"] = logo_gif_path.name
            out_plan["animated_logo_overlay"] = {
                "enabled": True,
                "asset": str(logo_gif_path),
                "boxes": logo_gif_boxes,
                "looped_to_video_end": True,
                "stretchable": True,
            }
            atomic_write_json(paths.plan, out_plan)
        else:
            out_plan["animated_logo_overlay"] = {"enabled": False}
        subtitle_style = render_overlays.get("subtitles") or {}
        if subtitle_style.get("enabled", False):
            from subtitle_png import prepare
            self.log("📝 Narration subtitles — Chromium PNG rendering")
            from subtitle_png import scaled
            track = prepare(out_plan["subtitle_segments"], scaled(subtitle_style, quality_scale(self.video_quality)),
                            (layout["cw"], layout["ch"]),
                            paths.work / "subtitle_png", final_audio_duration, should_stop=self.should_stop, log=self.log)
            render_overlays["_subtitle_png_track"] = track
            out_plan["subtitle_cues"] = [{k: c[k] for k in ("start", "end", "text")} for c in track["cues"]]
            out_plan["subtitle_srt"] = track["srt"]
            atomic_write_json(paths.plan, out_plan)
        if (render_overlays.get("_subtitle_png_track") or render_overlays.get("_cc_reminder")
                or brand_overlay_path or self.overlays.get("blur_boxes")
                or logo_gif_path
                or background_gif_path
                or str(self.overlays.get("title_text") or "").strip()
                or str(self.overlays.get("logo_path") or "").strip()
                or str(self.overlays.get("extra_text") or "").strip()
                or chapter_title_events):
            self.log("🎨 Production overlay pass — Brand / Blur / Title / Logo / Subtitles / Chapter titles...")
            video_for_mux = apply_production_overlays(
                self.ffmpeg, video_for_mux, paths.decorated_video_noaudio,
                render_overlays, encoder, paths.work, self.log, frame_size=(layout["cw"], layout["ch"]),
                quality=self.video_quality, layout=layout,
            )
        if getattr(self, "character_intro_events", None):
            self.log("Character introduction cards (v2 overlay) ...")
            video_for_mux = apply_character_intros(
                self.ffmpeg, video_for_mux, paths.work / "video_character_intros.mp4",
                self.character_intro_events, encoder, paths.work, self.log,
                frame_size=(layout["cw"], layout["ch"]), quality=self.video_quality,
            )
        self.log(f"🎧 {tts_label} audio mux...")
        volume_percent = int(getattr(self, "voice_volume_percent", 100) or 100)
        mux_volume_percent = 100 if opening_enabled else volume_percent
        if opening_enabled and volume_percent != 100:
            self.log(f"🔊 Voice volume {volume_percent}% was applied to narration/BGM before Startaudio; "
                     "the packaged opening track keeps its supplied level")
        elif volume_percent != 100:
            self.log(f"🔊 Voice volume {volume_percent}% applied at final mux (limiter on)")
        mux_audio(self.ffmpeg, video_for_mux, audio_for_mux, paths.final, mux_volume_percent)
        final_duration = probe_duration(self.ffprobe, paths.final)
        self.log(f"✅ FINAL READY: {paths.final}")
        self.log(f"⏱️ Final duration: {final_duration:.2f}s")
        srt = ""
        try:
            from subtitle_png import upload_srt
            srt = str(upload_srt(paths.final, out_plan["subtitle_segments"], out_plan.get("subtitle_srt")))
            self.log(f"📝 SRT for upload: {srt}")
        except Exception as exc:  # the video itself is finished
            self.log(f"⚠️ SRT for upload not written: {exc}")
        metadata_path_text = ""
        manifest_path_text = ""
        try:
            metadata_source["chapters"] = final_chapters
            metadata_source["opening_decision"] = metadata_draft.get("opening_decision", {})
            metadata_path, manifest_path, upload_manifest = write_publication_files(
                self.job_dir,
                metadata_source,
                video_path=paths.final,
                job_key=str(metadata_source.get("idempotency_key") or self.job_dir.name),
                chapters=final_chapters,
                captions_path=srt if srt and Path(srt).is_file() else None,
            )
            metadata_path_text, manifest_path_text = str(metadata_path), str(manifest_path)
            out_plan["youtube_metadata_file"] = metadata_path_text
            out_plan["youtube_upload_manifest"] = manifest_path_text
            atomic_write_json(paths.plan, out_plan)
            self.log(f"📋 YouTube metadata ready: {metadata_path.name} | upload manifest: {manifest_path.name} "
                     f"(private draft; review gates remain unset)")
        except Exception as exc:
            self.log(f"⚠️ YouTube metadata/manifest could not be finalized: {exc}")
        return {
            "audio": str(audio_for_mux),
            "plan": str(paths.plan),
            "final": str(paths.final),
            "srt": srt,
            "youtube_metadata": metadata_path_text,
            "youtube_upload_manifest": manifest_path_text,
            "segments": len(timing),
            "duration": final_duration,
        }
def apply_character_intros(ffmpeg, input_video, output_video, events, encoder, work_dir, log=_noop, frame_size=(1920,1080), quality="1080"):
    if not events:
        return input_video
    input_video = Path(input_video)
    output_video = Path(output_video)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(input_video)]
    for ev in events:
        cp = Path(ev["card_path"])
        if cp.is_file():
            cmd += ["-i", str(cp)]
    # filter
    graph = []
    current = "[0:v]"
    input_index = 1
    used = 0
    for ev in events:
        cp = Path(ev["card_path"])
        if not cp.is_file():
            continue
        idx = input_index
        input_index += 1
        used += 1
        start = float(ev.get("start", 0.0))
        dur = float(ev.get("duration", 2.0))
        end = start + dur
        out = f"vchar{used}"
        graph.append(f"{current}[{idx}:v]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})'[{out}]")
        current = f"[{out}]"
    if used == 0:
        return input_video
    graph.append(f"{current}format=yuv420p[vout]")
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-an"] + _encoder_args(encoder, quality) + ["-movflags", "+faststart", str(output_video)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0 or not output_video.is_file() or output_video.stat().st_size < 5000:
        log("Character intro overlay failed: " + p.stderr[-2000:])
        return input_video
    return output_video
