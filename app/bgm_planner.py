from __future__ import annotations

"""Narrative-aware background-music selection, intentionally independent of the render engine."""

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable


BGM_PLAN_VERSION = 3
BGM_PROMPT_VERSION = 3
DEFAULT_WINDOW_SECONDS = 90.0
DEFAULT_WINDOW_ITEMS = 22
DEFAULT_WINDOW_CHARS = 10_000


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_bgm_catalog(project_root: str | Path) -> dict[str, Any]:
    """Load enabled catalog tracks, rejecting paths that escape ``BGMs``.

    A changed audio file remains usable, but stale embedded loudness metadata is
    discarded so the mixer can measure it again before setting its gain.
    """
    root = Path(project_root).resolve()
    bgm_dir = (root / "BGMs").resolve()
    manifest = bgm_dir / "bgm_library.json"
    if not manifest.is_file():
        signature = hashlib.sha256(b"missing-bgm-library-v1").hexdigest()
        return {"root": bgm_dir, "manifest": manifest, "tracks": [], "fingerprint": signature}

    try:
        raw_bytes = manifest.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"BGM library is unreadable: {manifest}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        raise ValueError(f"BGM library must contain a tracks array: {manifest}")

    tracks: list[dict[str, Any]] = []
    signatures: list[str] = [hashlib.sha256(raw_bytes).hexdigest()]
    seen_ids: set[str] = set()
    for row in data["tracks"]:
        if not isinstance(row, dict) or not row.get("runtime_enabled", False):
            continue
        track_id = str(row.get("id") or "").strip()
        relative = str(row.get("file") or "").strip()
        if not track_id or not relative or track_id in seen_ids:
            continue
        seen_ids.add(track_id)
        candidate = (bgm_dir / relative).resolve()
        try:
            candidate.relative_to(bgm_dir)
        except ValueError:
            continue
        if not candidate.is_file():
            continue
        actual_sha = _sha256_file(candidate)
        registered_sha = str(row.get("sha256") or "").lower()
        track = dict(row)
        track["resolved_path"] = str(candidate)
        track["actual_sha256"] = actual_sha
        if registered_sha and registered_sha != actual_sha:
            # The BGM itself can still be used, but its previous loudness value
            # no longer describes the changed file.
            track["audio"] = dict(track.get("audio") or {})
            track["audio"]["integrated_lufs"] = None
            track["audio"]["true_peak_dbtp"] = None
        tracks.append(track)
        signatures.append(f"{track_id}:{actual_sha}")

    fingerprint = hashlib.sha256("\n".join(signatures).encode("utf-8")).hexdigest()
    return {"root": bgm_dir, "manifest": manifest, "tracks": tracks, "fingerprint": fingerprint}


def _unit_bounds(unit: dict[str, Any]) -> tuple[float, float]:
    start = unit.get("speech_start", unit.get("start", unit.get("video_start", 0.0)))
    end = unit.get("speech_end", unit.get("end", unit.get("video_end", start)))
    try:
        a, b = max(0.0, float(start)), max(0.0, float(end))
    except (TypeError, ValueError):
        a, b = 0.0, 0.0
    if b < a:
        b = a
    return a, b


def _unit_label(unit: dict[str, Any]) -> str:
    try:
        uid = int(unit.get("id", 0))
    except (TypeError, ValueError):
        uid = 0
    text = re.sub(r"\s+", " ", str(unit.get("source_text") or "")).strip()
    start, end = _unit_bounds(unit)
    return f"ID {uid:05d} [{start:.2f}-{end:.2f}s]: {text}"


def _group_units(
    units: list[dict[str, Any]],
    *,
    max_seconds: float = DEFAULT_WINDOW_SECONDS,
    max_items: int = DEFAULT_WINDOW_ITEMS,
    max_chars: int = DEFAULT_WINDOW_CHARS,
) -> list[dict[str, Any]]:
    """Build slow-changing, chronological cue windows rather than one choice per sentence."""
    windows: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    chars = 0

    def flush() -> None:
        nonlocal current, chars
        if not current:
            return
        start = _unit_bounds(current[0])[0]
        end = _unit_bounds(current[-1])[1]
        windows.append({"start_s": start, "end_s": max(start, end), "units": current})
        current, chars = [], 0

    for unit in units:
        if not isinstance(unit, dict):
            continue
        text_chars = len(str(unit.get("source_text") or ""))
        if current:
            span = _unit_bounds(unit)[1] - _unit_bounds(current[0])[0]
            if len(current) >= max_items or chars + text_chars > max_chars or span > max_seconds:
                flush()
        current.append(unit)
        chars += text_chars
    flush()
    return windows


def _public_track_metadata(track: dict[str, Any]) -> dict[str, Any]:
    music = track.get("music") if isinstance(track.get("music"), dict) else {}
    return {
        "id": str(track.get("id")),
        "family": str(music.get("family") or ""),
        "genre_tags": list(music.get("genre_tags") or []),
        "mood_tags": list(music.get("mood_tags") or []),
        "intensity_range_0_to_10": [music.get("intensity_min_10", 0), music.get("intensity_max_10", 10)],
        "tempo_bpm": music.get("tempo_bpm"),
        "instrument_tags": list(music.get("instrument_tags") or []),
        "vocals": bool(music.get("vocals", False)),
        "narration_safe_prompted": bool(music.get("narration_safe_prompted", False)),
    }


def _window_key(window: dict[str, Any], library_fingerprint: str) -> str:
    content = {
        "start_s": round(float(window["start_s"]), 3),
        "end_s": round(float(window["end_s"]), 3),
        "units": [
            {
                "id": unit.get("id"),
                "start": round(_unit_bounds(unit)[0], 3),
                "end": round(_unit_bounds(unit)[1], 3),
                "text": str(unit.get("source_text") or ""),
            }
            for unit in window["units"]
        ],
        "catalog": library_fingerprint,
        "prompt_version": BGM_PROMPT_VERSION,
    }
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _make_prompt(
    window: dict[str, Any],
    tracks: list[dict[str, Any]],
    previous: dict[str, Any] | None,
    index: int,
    total: int,
    story_context: Any = None,
) -> str:
    previous_choice = (previous or {}).get("track_id") or "none"
    rows = "\n".join(_unit_label(unit) for unit in window["units"])
    if isinstance(story_context, str):
        context_text = story_context.strip()
    else:
        context_text = json.dumps(story_context, ensure_ascii=False, default=str, sort_keys=True)
    context_text = context_text[:4_000] or "No global story context was available."
    return f"""
You are the Recap project's background-music script evaluator. Analyze this source transcript window and report its emotional profile and intensity. The application, not you, maps your scores to a registered asset.

WINDOW {index}/{total} — source-video time {window['start_s']:.2f}s to {window['end_s']:.2f}s.
PREVIOUS WINDOW'S CHOICE: {previous_choice}.
GLOBAL STORY CONTEXT (use for the overall arc; ground this specific choice in the transcript window):
{context_text}

SCORING RULES:
- Do NOT return any track ID, family ID, or asset choice. The program will map your scores to catalog metadata deterministically.
- Read the narrative meaning, emotional arc, tension, relief, pacing, and sensitivity from the transcript window, informed by global context. Do not infer a mood from genre alone.
- Return 1–5 concise English mood tags that describe this window (for example: neutral, investigation, uneasy, dread, action, loss, hopeful, wonder, playful).
- Set music_allowed=false when meaningful context is weak, the beat should be quiet/sensitive, or any music would distract from Burmese narration. Choose true only when a registered instrumental bed would genuinely support the story.
- Intensity is narrative intensity, not volume: 0 is calm/neutral and 10 is extreme. Do not inflate scores for ordinary dialogue.
- Preserve the emotional arc across windows. A repeated feeling is normal; there is no requirement for a change.
- Return only valid JSON; no markdown or prose outside JSON.

AVAILABLE REGISTERED TRACKS:
{json.dumps([_public_track_metadata(track) for track in tracks], ensure_ascii=False)}

SOURCE TRANSCRIPT:
{rows}

JSON schema:
{{"music_allowed":true,"mood":"short label","mood_tags":["investigation","uneasy"],"intensity_0_10":0,"confidence_0_1":0.0,"reason":"one concise sentence grounded in this window"}}
""".strip()


def _validate_evaluation(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("BGM evaluator response must be a JSON object")
    raw_allowed = payload.get("music_allowed", False)
    music_allowed = raw_allowed if isinstance(raw_allowed, bool) else str(raw_allowed).strip().lower() in {
        "1", "true", "yes", "allowed", "allow",
    }
    try:
        intensity = max(0, min(10, int(round(float(payload.get("intensity_0_10", 0))))))
    except (TypeError, ValueError):
        intensity = 0
    try:
        confidence = max(0.0, min(1.0, float(payload.get("confidence_0_1", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5
    mood = re.sub(r"\s+", " ", str(payload.get("mood") or "neutral")).strip()[:80] or "neutral"
    raw_tags = payload.get("mood_tags") or []
    if isinstance(raw_tags, str):
        raw_tags = re.split(r"[,;/|]", raw_tags)
    if not isinstance(raw_tags, list):
        raw_tags = []
    mood_tags = [re.sub(r"\s+", " ", str(tag)).strip().lower()[:48] for tag in raw_tags]
    mood_tags = [tag for tag in mood_tags if tag][:5]
    if not mood_tags and mood != "neutral":
        mood_tags = [mood]
    reason = re.sub(r"\s+", " ", str(payload.get("reason") or "")).strip()[:240]
    if confidence < 0.35:
        music_allowed = False
    return {
        "music_allowed": bool(music_allowed),
        "mood": mood,
        "mood_tags": mood_tags,
        "intensity_0_10": intensity,
        "confidence_0_1": round(confidence, 3),
        "reason": reason,
    }


_MOOD_EQUIVALENTS = {
    "mystery": {"investigation", "investigative", "curious", "uneasy", "suspense"},
    "investigation": {"mystery", "investigative", "curious", "uneasy", "suspense"},
    "suspense": {"mystery", "investigation", "uneasy", "tense"},
    "dread": {"dark", "psychological", "thriller", "tense", "uneasy"},
    "danger": {"peril", "action", "pursuit", "urgent"},
    "chase": {"action", "pursuit", "peril", "urgent"},
    "action": {"pursuit", "peril", "urgent", "propulsive"},
    "grief": {"loss", "reflective", "drama", "tender"},
    "sad": {"loss", "reflective", "drama", "tender"},
    "hope": {"hopeful", "resilience", "romantic", "warm"},
    "romance": {"hopeful", "resilience", "romantic", "warm"},
    "wonder": {"adventure", "science-fiction", "fantasy", "curious", "expansive"},
    "adventure": {"wonder", "science-fiction", "fantasy", "curious", "expansive"},
    "comedy": {"light", "witty", "quirky", "playful"},
    "humor": {"light", "witty", "quirky", "playful"},
    "neutral": {"documentary", "investigative", "focused", "calm"},
}


def _expand_mood_tags(values: list[str]) -> set[str]:
    expanded: set[str] = set()
    for value in values:
        normalized = str(value).lower().replace("_", " ").replace("-", " ")
        words = set(re.findall(r"[a-z0-9]+", normalized))
        expanded.update(words)
        for word in words:
            expanded.update(_MOOD_EQUIVALENTS.get(word, set()))
    return expanded


def _select_track_from_matrix(
    evaluation: dict[str, Any],
    tracks: list[dict[str, Any]],
    previous_track_id: str = "none",
) -> dict[str, Any]:
    """Deterministically match AI mood/intensity scores to catalog metadata."""
    result = dict(evaluation)
    if not result.get("music_allowed") or float(result.get("confidence_0_1", 0.0)) < 0.35:
        result["track_id"] = "none"
        return result

    requested_tags = list(result.get("mood_tags") or [])
    if result.get("mood"):
        requested_tags.append(str(result["mood"]))
    requested = _expand_mood_tags(requested_tags)
    intensity = float(result.get("intensity_0_10", 0))
    candidates: list[tuple[float, int, str]] = []
    for order, track in enumerate(tracks):
        music = track.get("music") if isinstance(track.get("music"), dict) else {}
        track_id = str(track.get("id") or "").strip().lower()
        if not track_id:
            continue
        tags = list(music.get("mood_tags") or [])
        tags.extend([str(music.get("family") or "").replace("_", " ")])
        tags.extend(list(music.get("genre_tags") or []))
        candidate_tags = _expand_mood_tags([str(tag) for tag in tags])
        overlap = requested & candidate_tags
        try:
            low = float(music.get("intensity_min_10", 0))
            high = float(music.get("intensity_max_10", 10))
        except (TypeError, ValueError):
            low, high = 0.0, 10.0
        distance = max(low - intensity, 0.0, intensity - high)
        score = 3.0 * len(overlap) - 1.0 * distance
        if track_id == str(previous_track_id or "none").lower() and distance <= 1.5:
            score += 1.75  # hysteresis: keep a fitting track unless the new mood clearly differs
        candidates.append((score, -order, track_id))
    if not candidates:
        result["track_id"] = "none"
        return result
    result["track_id"] = max(candidates)[2]
    return result


def evaluate_bgm_cues(
    ai: Any,
    units: list[dict[str, Any]],
    catalog: dict[str, Any],
    *,
    cache_path: str | Path,
    source_fingerprint: str,
    story_context: Any = None,
    request_json: Callable[..., Any],
    log: Callable[[str], None],
    should_stop: Callable[[], bool],
    fatal_errors: tuple[type[BaseException], ...] = (),
) -> dict[str, Any]:
    """Evaluate and cache one BGM choice per window after story context, before translation.

    Each completed window is flushed immediately, so stopping or a later API
    failure does not discard earlier music reasoning. Invalid model output is
    safely treated as silence for that window; it never blocks translation.
    """
    context_bytes = json.dumps(story_context, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    context_fingerprint = hashlib.sha256(context_bytes).hexdigest()
    effective_source_fingerprint = hashlib.sha256(
        f"{source_fingerprint}|context:{context_fingerprint}".encode("utf-8")
    ).hexdigest()
    tracks = list(catalog.get("tracks") or [])
    library_fingerprint = str(catalog.get("fingerprint") or "")
    if not tracks or not units:
        return {
            "version": BGM_PLAN_VERSION,
            "source_fingerprint": effective_source_fingerprint,
            "library_fingerprint": library_fingerprint,
            "cues": [],
            "windows": 0,
        }

    windows = _group_units(units)
    path = Path(cache_path)
    cache: dict[str, Any] = {
        "version": BGM_PLAN_VERSION,
        "prompt_version": BGM_PROMPT_VERSION,
        "source_fingerprint": effective_source_fingerprint,
        "library_fingerprint": library_fingerprint,
        "window_results": {},
    }
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if (
                saved.get("version") == BGM_PLAN_VERSION
                and saved.get("prompt_version") == BGM_PROMPT_VERSION
                and saved.get("source_fingerprint") == effective_source_fingerprint
                and saved.get("library_fingerprint") == library_fingerprint
                and isinstance(saved.get("window_results"), dict)
            ):
                cache = saved
                log(f"♻️ BGM evaluation checkpoint reuse — {len(cache['window_results'])}/{len(windows)} windows")
        except Exception:
            pass

    results: list[dict[str, Any]] = []
    for index, window in enumerate(windows, 1):
        if should_stop():
            raise InterruptedError("STOP requested during BGM script evaluation")
        key = _window_key(window, library_fingerprint)
        choice = cache["window_results"].get(key)
        if not isinstance(choice, dict):
            prompt = _make_prompt(
                window, tracks, results[-1] if results else None, index, len(windows), story_context=story_context,
            )
            try:
                payload = request_json(ai, prompt, log=log)
                evaluation = _validate_evaluation(payload)
                previous_track = results[-1].get("track_id", "none") if results else "none"
                choice = _select_track_from_matrix(evaluation, tracks, previous_track)
            except fatal_errors:
                raise
            except InterruptedError:
                raise
            except Exception as exc:
                log(f"⚠️ BGM evaluator window {index}/{len(windows)} unavailable; use silence for this window: {str(exc)[:180]}")
                choice = {
                    "track_id": "none",
                    "music_allowed": False,
                    "mood": "unknown",
                    "mood_tags": [],
                    "intensity_0_10": 0,
                    "confidence_0_1": 0.0,
                    "reason": "Safe fallback: evaluator response was unavailable.",
                }
            cache["window_results"][key] = choice
            _atomic_json(path, cache)
        results.append({
            "source_start_s": round(float(window["start_s"]), 3),
            "source_end_s": round(float(window["end_s"]), 3),
            **choice,
        })
        log(f"🎼 BGM window {index}/{len(windows)}: {choice['track_id']} | {choice['mood']} | "
            f"confidence {float(choice['confidence_0_1']):.2f}")

    return {
        "version": BGM_PLAN_VERSION,
        "prompt_version": BGM_PROMPT_VERSION,
        "source_fingerprint": effective_source_fingerprint,
        "library_fingerprint": library_fingerprint,
        "windows": len(windows),
        "cues": results,
        "checkpoint_file": str(path),
    }
