from __future__ import annotations

"""Resumable narration levelling and restrained BGM mixing helpers."""

import hashlib
import json
import math
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any, Callable


VOICE_PROCESS_VERSION = "voice-leveler-v5-native-tts-concat-duration-guard"
VOICE_EQ_VERSION = "joined-voice-air-eq-v1"
VOICE_EQ_PROFILE = {
    "version": VOICE_EQ_VERSION,
    "highpass_hz": 70.0,
    "low_mid_hz": 280.0,
    "low_mid_gain_db": -0.7,
    "presence_hz": 3600.0,
    "presence_gain_db": 0.5,
    "air_hz": 10000.0,
    "air_gain_db": 0.8,
}
VOICE_TARGET_LUFS = -18.0
VOICE_TRUE_PEAK_CEILING_DBTP = -1.0
BGM_MIX_VERSION = "bgm-duck-mix-v2"
BGM_TARGET_LUFS = -24.0
BGM_TRUE_PEAK_CEILING_DBTP = -6.0
BGM_TRANSITION_GAP_SECONDS = 0.35
BGM_FADE_SECONDS = 1.2
VOICE_ONSET_EXCESS_THRESHOLD_DB = 3.5
VOICE_ONSET_MAX_REDUCTION_DB = 1.0


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _run(cmd: list[str], *, label: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"{label} failed:\n{result.stderr[-4000:]}")
    return result


def voice_eq_filter() -> str:
    """Build the intentionally subtle, editable EQ for the joined narration master."""
    p = VOICE_EQ_PROFILE
    return ",".join((
        f"highpass=f={p['highpass_hz']:g}:poles=2",
        f"equalizer=f={p['low_mid_hz']:g}:t=q:w=0.8:g={p['low_mid_gain_db']:g}",
        f"equalizer=f={p['presence_hz']:g}:t=q:w=0.8:g={p['presence_gain_db']:g}",
        f"highshelf=f={p['air_hz']:g}:g={p['air_gain_db']:g}:p=1",
    ))


def apply_voice_eq(
    ffmpeg: str,
    source: str | Path,
    output: str | Path,
    *,
    work_dir: str | Path,
    checkpoint_path: str | Path,
    source_fingerprint: str,
    log: Callable[[str], None] = lambda _message: None,
) -> dict[str, Any]:
    """Apply gentle EQ once to the joined narration, preserving source clips and resuming safely."""
    source_path, output_path = Path(source), Path(output)
    checkpoint = Path(checkpoint_path)
    if checkpoint.is_file() and _is_valid_pcm_wav(output_path):
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if (saved.get("source_fingerprint") == source_fingerprint
                    and saved.get("processing_version") == VOICE_EQ_VERSION
                    and saved.get("profile") == VOICE_EQ_PROFILE):
                log(f"♻️ Joined narration EQ reuse — {output_path.name}")
                return dict(saved.get("metrics") or {})
        except Exception:
            pass

    Path(work_dir).mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp = output_path.with_name(output_path.stem + ".partial.wav")
    try:
        _run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source_path),
            "-af", voice_eq_filter(), "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(temp),
        ], label="Gentle narration EQ")
        if not _is_valid_pcm_wav(temp):
            raise RuntimeError("Gentle narration EQ produced an invalid or incomplete WAV.")
        temp.replace(output_path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise

    metrics = {
        "processing_version": VOICE_EQ_VERSION,
        "profile": dict(VOICE_EQ_PROFILE),
        "filter": voice_eq_filter(),
    }
    _atomic_json(checkpoint, {
        "processing_version": VOICE_EQ_VERSION,
        "source_fingerprint": source_fingerprint,
        "profile": VOICE_EQ_PROFILE,
        "output_file": str(output_path),
        "metrics": metrics,
    })
    log("🎛️ Gentle EQ on joined narration only: HPF 70 Hz; 280 Hz −0.7 dB; "
        "3.6 kHz +0.5 dB; 10 kHz shelf +0.8 dB")
    return metrics


def _is_valid_pcm_wav(path: str | Path) -> bool:
    try:
        with wave.open(str(path), "rb") as reader:
            return (
                reader.getnchannels() == 2
                and reader.getsampwidth() == 2
                and reader.getframerate() == 48_000
                and reader.getnframes() > 12_000
            )
    except (OSError, EOFError, wave.Error):
        return False


def measure_true_peak_dbtp(ffmpeg: str, source: str | Path) -> float:
    """Measure the programme true peak with FFmpeg's oversampled EBU R128 scanner."""
    result = _run([
        ffmpeg, "-hide_banner", "-nostats", "-i", str(source),
        "-filter_complex", "ebur128=peak=true", "-f", "null", "-",
    ], label="True-peak measurement")
    summary = result.stderr.rsplit("Summary:", 1)[-1]
    match = re.search(r"^\s*Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS\s*$", summary, re.MULTILINE)
    if not match:
        raise RuntimeError("FFmpeg ebur128 did not report a true peak; update FFmpeg and retry.")
    return float(match.group(1))


def measure_integrated_lufs_pyloudnorm(
    ffmpeg: str,
    source: str | Path,
    work_dir: str | Path,
    *,
    cache_tag: str = "programme",
) -> float:
    """Measure integrated loudness with PyLoudnorm on a small mono analysis proxy."""
    try:
        import numpy as np
        import pyloudnorm as pyln
    except Exception as exc:
        raise RuntimeError(
            "NumPy and pyloudnorm are required for narration loudness processing. Run "
            "INSTALL_REQUIREMENTS.bat or install the updated requirements.txt, then Resume; "
            "generated TTS WAVs are retained."
        ) from exc

    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    proxy = work / f"lufs_measure_{re.sub(r'[^A-Za-z0-9_-]', '_', cache_tag)}.wav"
    _run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(proxy),
    ], label="PyLoudnorm analysis proxy")
    with wave.open(str(proxy), "rb") as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        raw = reader.readframes(reader.getnframes())
    if channels != 1 or width != 2 or rate <= 0:
        raise RuntimeError("PyLoudnorm analysis proxy must be mono 16-bit PCM.")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if samples.size < int(rate * 0.4):
        raise RuntimeError("Audio is too short for integrated loudness measurement.")
    meter = pyln.Meter(rate)
    try:
        loudness = float(meter.integrated_loudness(samples))
    except Exception as exc:
        raise RuntimeError(f"PyLoudnorm could not measure the narration: {exc}") from exc
    if not math.isfinite(loudness):
        raise RuntimeError("PyLoudnorm returned non-finite integrated loudness.")
    return loudness


def _opening_gain_curve(
    samples: Any,
    rate: int,
    channels: int,
    timing: list[dict[str, Any]],
    *,
    noise_gate_db: float = -48.0,
    excess_threshold_db: float = VOICE_ONSET_EXCESS_THRESHOLD_DB,
    max_reduction_db: float = VOICE_ONSET_MAX_REDUCTION_DB,
) -> tuple[Any, list[dict[str, Any]]]:
    """Build a single continuous 10-ms gain curve, correcting only measured loud openings.

    The curve spans the already-concatenated narration. It is not reset or
    independently normalized at clip boundaries. A short attack pad, capped
    attenuation, and a gradual recovery avoid clicks or a hard sentence fade.
    """
    import numpy as np

    if rate < 100 or rate % 100:
        raise ValueError(f"Expected a sample rate divisible into 10-ms frames, got {rate} Hz.")
    samples_per_frame = rate // 100
    total_frames = samples.shape[0] // samples_per_frame
    gain = np.ones(total_frames, dtype=np.float32)
    corrections: list[dict[str, Any]] = []
    gate = 10.0 ** (noise_gate_db / 20.0)

    for row in timing:
        try:
            seg_start = max(0.0, float(row.get("audio_start", 0.0)))
            seg_end = max(seg_start, float(row.get("audio_end", seg_start)))
        except (TypeError, ValueError):
            continue
        first_frame = min(total_frames, int(seg_start * 100))
        last_frame = min(total_frames, int(seg_end * 100))
        if last_frame - first_frame < 45:
            continue
        frame_samples = samples[first_frame * samples_per_frame:last_frame * samples_per_frame]
        count = len(frame_samples) // samples_per_frame
        if count < 45:
            continue
        blocks = frame_samples[:count * samples_per_frame].reshape(count, samples_per_frame, channels)
        block_f = blocks.astype(np.float32)
        rms = np.sqrt(np.mean(block_f * block_f, axis=(1, 2))) / 32768.0
        active = np.flatnonzero(rms > gate)
        if not active.size:
            continue
        onset = int(active[0])
        attack_end = min(count, onset + 30)       # first 300 ms of voiced audio
        body_start = min(count, onset + 30)       # compare with the following phrase body
        body_end = min(count, onset + 145)        # up to 1.45 s after speech onset
        attack_levels = rms[onset:attack_end]
        body_levels = rms[body_start:body_end]
        attack_levels = attack_levels[attack_levels > gate]
        body_levels = body_levels[body_levels > gate]
        if attack_levels.size < 5 or body_levels.size < 8:
            continue
        attack_db = 20.0 * math.log10(max(float(np.median(attack_levels)), 1e-8))
        body_db = 20.0 * math.log10(max(float(np.median(body_levels)), 1e-8))
        excess = attack_db - body_db
        reduction = min(max_reduction_db, max(0.0, excess - excess_threshold_db))
        if reduction < 0.5:
            continue

        attenuation = 10.0 ** (-reduction / 20.0)
        onset_frame = first_frame + onset
        segment_end_frame = last_frame
        ramp_start = max(first_frame, onset_frame - 5)  # use preceding silence where available
        hold_end = min(segment_end_frame, onset_frame + 25)
        release_end = min(segment_end_frame, onset_frame + 90)
        local_gain = np.ones(max(0, release_end - ramp_start), dtype=np.float32)
        if local_gain.size == 0:
            continue
        ramp_count = max(1, onset_frame - ramp_start)
        if onset_frame > ramp_start:
            local_gain[:ramp_count] = np.linspace(1.0, attenuation, ramp_count, endpoint=False, dtype=np.float32)
        hold_offset = max(0, onset_frame - ramp_start)
        hold_end_offset = max(hold_offset, hold_end - ramp_start)
        local_gain[hold_offset:hold_end_offset] = attenuation
        if release_end > hold_end:
            release_count = release_end - hold_end
            local_gain[hold_end_offset:] = np.linspace(attenuation, 1.0, release_count, endpoint=True, dtype=np.float32)
        section = gain[ramp_start:release_end]
        gain[ramp_start:release_end] = np.minimum(section, local_gain)
        corrections.append({
            "segment_id": row.get("segment_id"),
            "attack_lufs_proxy_dbfs": round(attack_db, 2),
            "body_lufs_proxy_dbfs": round(body_db, 2),
            "opening_excess_db": round(excess, 2),
            "opening_attenuation_db": round(reduction, 2),
        })

    return gain, corrections


def level_opening_bursts(
    source: str | Path,
    output: str | Path,
    timing: list[dict[str, Any]],
    *,
    log: Callable[[str], None] = lambda _message: None,
) -> dict[str, Any]:
    """Attenuate only measured loud clip openings in one continuous joined voice file."""
    import numpy as np

    source_path, output_path = Path(source), Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp = output_path.with_name(output_path.stem + ".partial.wav")
    try:
        with wave.open(str(source_path), "rb") as reader:
            params = reader.getparams()
            raw = bytearray(reader.readframes(params.nframes))
        if params.sampwidth != 2 or params.nchannels not in (1, 2):
            raise RuntimeError("Voice leveler expects 16-bit mono/stereo PCM from the Smart Sync audio concat.")
        samples = np.frombuffer(raw, dtype="<i2").reshape(-1, params.nchannels)
        gain_frames, corrections = _opening_gain_curve(samples, params.framerate, params.nchannels, timing)
        samples_per_frame = params.framerate // 100
        changed = np.flatnonzero(gain_frames < 0.9999)
        if changed.size:
            starts = np.r_[0, np.flatnonzero(np.diff(changed) > 1) + 1]
            ends = np.r_[starts[1:], len(changed)]
            for a, b in zip(starts, ends):
                first_frame, last_frame = int(changed[a]), int(changed[b - 1]) + 1
                sample_start = first_frame * samples_per_frame
                sample_end = min(last_frame * samples_per_frame, samples.shape[0])
                factors = np.repeat(gain_frames[first_frame:last_frame], samples_per_frame)[:sample_end - sample_start]
                region = samples[sample_start:sample_end].astype(np.float32)
                region *= factors.reshape(-1, 1)
                samples[sample_start:sample_end] = np.clip(np.rint(region), -32768, 32767).astype("<i2")
        with wave.open(str(temp), "wb") as writer:
            writer.setparams(params)
            writer.writeframes(raw)
        temp.replace(output_path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise

    if corrections:
        mean_cut = sum(x["opening_attenuation_db"] for x in corrections) / len(corrections)
        max_cut = max(x["opening_attenuation_db"] for x in corrections)
        log(f"🎚️ Continuous onset control: softened {len(corrections)} measured TTS openings; "
            f"mean cut {mean_cut:.1f} dB, max cut {max_cut:.1f} dB (cap {VOICE_ONSET_MAX_REDUCTION_DB:.1f} dB)")
    else:
        log("🎚️ Continuous onset control: no opening excess above threshold; narration left unchanged")
    return {
        "corrections": corrections,
        "corrected_segments": len(corrections),
        "onset_excess_threshold_db": VOICE_ONSET_EXCESS_THRESHOLD_DB,
        "max_opening_reduction_db": VOICE_ONSET_MAX_REDUCTION_DB,
        "processing_version": VOICE_PROCESS_VERSION,
    }


def normalize_voice_audio(
    ffmpeg: str,
    source: str | Path,
    output: str | Path,
    *,
    timing: list[dict[str, Any]],
    work_dir: str | Path,
    checkpoint_path: str | Path,
    source_fingerprint: str,
    log: Callable[[str], None] = lambda _message: None,
    target_lufs: float = VOICE_TARGET_LUFS,
    true_peak_ceiling_dbtp: float = VOICE_TRUE_PEAK_CEILING_DBTP,
) -> dict[str, Any]:
    """Create a resumable leveled narration master using PyLoudnorm and a true-peak cap."""
    source_path, output_path = Path(source), Path(output)
    work = Path(work_dir)
    checkpoint = Path(checkpoint_path)
    if checkpoint.is_file() and _is_valid_pcm_wav(output_path):
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if (saved.get("source_fingerprint") == source_fingerprint
                    and saved.get("processing_version") == VOICE_PROCESS_VERSION
                    and saved.get("voice_eq_profile") == VOICE_EQ_PROFILE):
                log(f"♻️ Normalized narration reuse — {output_path.name}")
                return dict(saved.get("metrics") or {})
        except Exception:
            pass

    work.mkdir(parents=True, exist_ok=True)
    eq_master = work / "voice_eq_joined.wav"
    eq_metrics = apply_voice_eq(
        ffmpeg, source_path, eq_master, work_dir=work,
        checkpoint_path=work / "voice_eq_checkpoint.json",
        source_fingerprint=source_fingerprint, log=log,
    )
    opened = work / "voice_opening_levelled.wav"
    stats = level_opening_bursts(eq_master, opened, timing, log=log)
    measured_lufs = measure_integrated_lufs_pyloudnorm(ffmpeg, opened, work, cache_tag="voice_before")
    measured_peak = measure_true_peak_dbtp(ffmpeg, opened)
    desired_gain = float(target_lufs) - measured_lufs
    peak_limited_gain = float(true_peak_ceiling_dbtp) - measured_peak
    applied_gain = min(desired_gain, peak_limited_gain)
    temp = output_path.with_name(output_path.stem + ".partial.wav")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(opened),
            "-af", f"volume={applied_gain:.5f}dB", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", str(temp),
        ], label="PyLoudnorm gain render")
        if not _is_valid_pcm_wav(temp):
            raise RuntimeError("PyLoudnorm produced an invalid or incomplete narration WAV.")
        post_lufs = measure_integrated_lufs_pyloudnorm(ffmpeg, temp, work, cache_tag="voice_after")
        post_peak = measure_true_peak_dbtp(ffmpeg, temp)
        if post_peak > true_peak_ceiling_dbtp + 0.05:
            correction = float(true_peak_ceiling_dbtp) - post_peak - 0.1
            second = output_path.with_name(output_path.stem + ".peakfix.wav")
            _run([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(temp),
                "-af", f"volume={correction:.5f}dB", "-ar", "48000", "-ac", "2",
                "-c:a", "pcm_s16le", str(second),
            ], label="True-peak safety correction")
            if not _is_valid_pcm_wav(second):
                raise RuntimeError("True-peak safety correction produced an invalid narration WAV.")
            temp.unlink(missing_ok=True)
            second.replace(temp)
            applied_gain += correction
            post_lufs = measure_integrated_lufs_pyloudnorm(ffmpeg, temp, work, cache_tag="voice_after_peakfix")
            post_peak = measure_true_peak_dbtp(ffmpeg, temp)
        temp.replace(output_path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise

    metrics = {
        **stats,
        "voice_eq_profile": dict(VOICE_EQ_PROFILE),
        "voice_eq_processing_version": VOICE_EQ_VERSION,
        "voice_eq_metrics": eq_metrics,
        "target_lufs": float(target_lufs),
        "measured_before_lufs": round(measured_lufs, 2),
        "measured_after_lufs": round(post_lufs, 2),
        "measured_before_true_peak_dbtp": round(measured_peak, 2),
        "measured_after_true_peak_dbtp": round(post_peak, 2),
        "true_peak_ceiling_dbtp": float(true_peak_ceiling_dbtp),
        "applied_program_gain_db": round(applied_gain, 3),
        "processing_version": VOICE_PROCESS_VERSION,
    }
    _atomic_json(checkpoint, {
        "processing_version": VOICE_PROCESS_VERSION,
        "source_fingerprint": source_fingerprint,
        "voice_eq_profile": VOICE_EQ_PROFILE,
        "output_file": str(output_path),
        "metrics": metrics,
    })
    log(f"✅ Narration loudness: {post_lufs:.1f} LUFS integrated | true peak {post_peak:.1f} dBTP "
        f"| whole-program gain {applied_gain:+.1f} dB")
    return metrics


def _measure_bgm_lufs_ebur128(ffmpeg: str, path: str | Path) -> tuple[float, float]:
    result = _run([
        ffmpeg, "-hide_banner", "-nostats", "-i", str(path),
        "-filter_complex", "ebur128=peak=true", "-f", "null", "-",
    ], label="BGM loudness measurement")
    summary = result.stderr.rsplit("Summary:", 1)[-1]
    lufs_match = re.search(r"^\s*I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS\s*$", summary, re.MULTILINE)
    peak_match = re.search(r"^\s*Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS\s*$", summary, re.MULTILINE)
    if not lufs_match or not peak_match:
        raise RuntimeError(f"FFmpeg did not return BGM loudness/peak stats for {path}")
    return float(lufs_match.group(1)), float(peak_match.group(1))


def _merge_music_events(cues: list[dict[str, Any]], duration: float, track_ids: set[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for cue in sorted(cues, key=lambda row: float(row.get("audio_start_s", 0.0))):
        try:
            start = max(0.0, min(duration, float(cue.get("audio_start_s", 0.0))))
            end = max(start, min(duration, float(cue.get("audio_end_s", start))))
        except (TypeError, ValueError):
            continue
        if end - start < 0.35:
            continue
        track_id = str(cue.get("track_id") or "none").strip().lower()
        if track_id not in track_ids:
            track_id = "none"
        row = {"track_id": track_id, "start_s": start, "end_s": end}
        if rows and rows[-1]["track_id"] == track_id and start <= rows[-1]["end_s"] + 0.35:
            rows[-1]["end_s"] = max(rows[-1]["end_s"], end)
            continue
        rows.append(row)
    return rows


def mix_voice_with_bgm(
    ffmpeg: str,
    voice_path: str | Path,
    cues: list[dict[str, Any]],
    catalog: dict[str, Any],
    output_path: str | Path,
    *,
    work_dir: str | Path,
    checkpoint_path: str | Path,
    source_fingerprint: str,
    duration_seconds: float,
    log: Callable[[str], None] = lambda _message: None,
    target_bgm_lufs: float = BGM_TARGET_LUFS,
    transition_gap_seconds: float = BGM_TRANSITION_GAP_SECONDS,
    fade_seconds: float = BGM_FADE_SECONDS,
) -> dict[str, Any] | None:
    """Loop registered tracks, fade at changes, leave optional silence, and duck under the voice."""
    voice = Path(voice_path)
    output = Path(output_path)
    work = Path(work_dir)
    track_rows = list(catalog.get("tracks") or [])
    by_id = {str(row.get("id") or "").strip().lower(): row for row in track_rows}
    events = _merge_music_events(cues, float(duration_seconds), set(by_id))
    active = [row for row in events if row["track_id"] != "none" and row["end_s"] - row["start_s"] >= 0.8]
    if not active:
        return None

    checkpoint = Path(checkpoint_path)
    if checkpoint.is_file() and _is_valid_pcm_wav(output):
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if saved.get("source_fingerprint") == source_fingerprint and saved.get("processing_version") == BGM_MIX_VERSION:
                log(f"♻️ BGM mix reuse — {output.name}")
                return dict(saved.get("metrics") or {})
        except Exception:
            pass

    work.mkdir(parents=True, exist_ok=True)
    inputs: list[tuple[dict[str, Any], Path, float]] = []
    event_index = {id(row): i for i, row in enumerate(events)}
    for row in active:
        track = by_id[row["track_id"]]
        audio_meta = track.get("audio") if isinstance(track.get("audio"), dict) else {}
        try:
            integrated = float(audio_meta.get("integrated_lufs"))
            peak = float(audio_meta.get("true_peak_dbtp"))
        except (TypeError, ValueError):
            integrated, peak = _measure_bgm_lufs_ebur128(ffmpeg, track["resolved_path"])
        gain = min(float(target_bgm_lufs) - integrated, BGM_TRUE_PEAK_CEILING_DBTP - peak)
        inputs.append((row, Path(track["resolved_path"]), gain))

    args: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for _row, path, _gain in inputs:
        args.extend(["-stream_loop", "-1", "-i", str(path)])
    voice_input = len(inputs)
    args.extend(["-i", str(voice)])

    filters: list[str] = []
    music_labels: list[str] = []
    for i, (row, _path, gain) in enumerate(inputs):
        start, end = float(row["start_s"]), float(row["end_s"])
        next_event_index = event_index.get(id(row), -1) + 1
        next_event = events[next_event_index] if 0 <= next_event_index < len(events) else None
        prev_event = events[event_index[id(row)] - 1] if event_index.get(id(row), 0) > 0 else None
        duration = max(0.1, end - start)
        changed_from_previous = prev_event is None or prev_event["track_id"] != row["track_id"]
        changed_to_next = next_event is None or next_event["track_id"] != row["track_id"]
        delay_s = 0.0
        if changed_from_previous and prev_event is not None and prev_event["track_id"] != "none":
            delay_s = min(float(transition_gap_seconds), max(0.0, duration / 4.0))
        effective_duration = max(0.1, duration - delay_s)
        fade_in = min(float(fade_seconds), effective_duration / 3.0) if changed_from_previous else 0.0
        fade_out = min(float(fade_seconds), effective_duration / 3.0) if changed_to_next else 0.0
        filters.append(f"[{i}:a]atrim=duration={effective_duration:.3f},asetpts=PTS-STARTPTS,"
                       f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                       f"volume={gain:.4f}dB"
                       + (f",afade=t=in:st=0:d={fade_in:.3f}" if fade_in > 0 else "")
                       + (f",afade=t=out:st={max(0.0, effective_duration-fade_out):.3f}:d={fade_out:.3f}" if fade_out > 0 else "")
                       + (f",adelay={int(round((start+delay_s)*1000))}|{int(round((start+delay_s)*1000))}" if start + delay_s > 0 else "")
                       + f"[m{i}]")
        music_labels.append(f"[m{i}]")

    if len(music_labels) == 1:
        filters.append(f"{music_labels[0]}anull[music]")
    else:
        filters.append("".join(music_labels) + f"amix=inputs={len(music_labels)}:duration=longest:dropout_transition=0:normalize=0[music]")
    filters.extend([
        f"[{voice_input}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asplit=2[voice][sidechain]",
        "[music][sidechain]sidechaincompress=threshold=0.060:ratio=3:attack=25:release=600:makeup=1[ducked]",
        "[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0:weights='1 1',"
        "alimiter=limit=0.891:attack=5:release=80:level=disabled[out]",
    ])
    graph = ";".join(filters)
    temp = output.with_name(output.stem + ".partial.wav")
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        _run([
            *args, "-filter_complex", graph, "-map", "[out]", "-t", f"{duration_seconds:.3f}",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(temp),
        ], label="Ducked BGM mix")
        if not _is_valid_pcm_wav(temp):
            raise RuntimeError("BGM mixer produced an invalid or incomplete WAV.")
        temp.replace(output)
    except Exception:
        temp.unlink(missing_ok=True)
        raise

    metrics = {
        "active_track_events": len(active),
        "target_music_lufs_before_ducking": float(target_bgm_lufs),
        "sidechain": {"threshold": 0.060, "ratio": 3.0, "attack_ms": 25, "release_ms": 600},
        "transition_gap_seconds": float(transition_gap_seconds),
        "fade_seconds": float(fade_seconds),
        "mix_limiter_ceiling_dbfs": -1.0,
        "output_file": str(output),
        "events": [{"track_id": row["track_id"], "start_s": round(row["start_s"], 3), "end_s": round(row["end_s"], 3)} for row in active],
        "processing_version": BGM_MIX_VERSION,
    }
    _atomic_json(checkpoint, {
        "processing_version": BGM_MIX_VERSION,
        "source_fingerprint": source_fingerprint,
        "metrics": metrics,
    })
    log(f"🎼 BGM mixed: {len(active)} musical span(s), music target {target_bgm_lufs:.0f} LUFS before speech ducking; "
        f"{transition_gap_seconds:.2f}s transition gap, {fade_seconds:.1f}s fades")
    return metrics
