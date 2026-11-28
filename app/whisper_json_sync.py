"""Preview and atomically apply edits to cached Whisper segment text.

Users may edit ``segments[].text`` and the corresponding
``segments[].words[].text`` values in whisper_transcript.json. The immutable
baseline protects transcript IDs, segment timing, word timing, and other fields.
Word timing is retained when the edited word text still reconstructs the edited
segment sentence; otherwise the planner falls back to that segment's time envelope.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


class WhisperJsonEditError(ValueError):
    """A Whisper JSON edit cannot be safely applied."""


BASELINE_FILENAME = "whisper_transcript_edit_baseline.json"
_INVALIDATED_FILES = (
    "smart_sync_plan.json",
    "atomic_units.json",
    "story_context.json",
    "story_context_checkpoint.json",
    "bgm_cue_plan.json",
)
_BACKUP_FILES = (
    "whisper_transcript.json",
    "whisper_transcript.txt",
    BASELINE_FILENAME,
    "planner_checkpoint.json",
    *_INVALIDATED_FILES,
)


@dataclass(frozen=True)
class WhisperJsonChange:
    segment_index: int
    transcript_id: Any
    start: float | None
    end: float | None
    old_text: str
    new_text: str
    word_timing_preserved: bool


@dataclass(frozen=True)
class WhisperJsonPreview:
    updated_transcript: dict[str, Any]
    transcript_text: str
    changes: tuple[WhisperJsonChange, ...]
    transcript_signature: tuple[int, int]
    baseline_signature: tuple[int, int]
    source_title_restored: bool


@dataclass(frozen=True)
class WhisperJsonEditResult:
    preview: WhisperJsonPreview
    backup_dir: Path
    invalidated_files: tuple[str, ...]


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise WhisperJsonEditError(f"Could not read {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise WhisperJsonEditError(f"{label} must contain a JSON object.")
    return value


def _verified_state(job_dir: Path, transcript: dict[str, Any]) -> dict[str, Any]:
    state_path = job_dir / "planner_checkpoint.json"
    if not state_path.is_file():
        raise WhisperJsonEditError("Planner checkpoint is missing. Run START until the Whisper transcript stage completes.")
    state = _read_json(state_path, "planner_checkpoint.json")
    if state.get("transcript_ready") is not True:
        raise WhisperJsonEditError("Whisper is not marked complete yet. Wait until the transcript stage finishes.")
    try:
        source = Path(str(state["source_path"])).resolve()
        planner_mode = str(state["planner_mode"])
        direction = str(state["translation_direction"])
        model = str(transcript["model"])
        language = str(transcript["language"])
        expected = str(state["source_fingerprint"])
        from recap_planner import _source_fingerprint_for_mode

        mode = f"{planner_mode}|{direction}|whisper:{model}:{language}"
        actual = _source_fingerprint_for_mode(source, mode)
    except Exception as exc:
        raise WhisperJsonEditError(f"Could not verify the transcript against its source video: {exc}") from exc
    if actual != expected:
        raise WhisperJsonEditError(
            "The source video has changed since this transcript was created. Run START / RESUME to refresh Whisper first."
        )
    return state


def _normalised_text(text: str) -> str:
    return " ".join(text.split())


def _word_text_matches_segment(words: Any, segment_text: str) -> bool:
    if not isinstance(words, list) or not words:
        return False
    if not all(isinstance(word, dict) and isinstance(word.get("text"), str) for word in words):
        return False
    joined = " ".join(word["text"] for word in words)
    return _normalised_text(joined) == _normalised_text(segment_text)


def _legacy_transcript_is_unedited(job_dir: Path, transcript: dict[str, Any]) -> bool:
    """Check mirrored transcript text before seeding a baseline for an older job."""
    segments = transcript.get("segments")
    full_text = transcript.get("text")
    mirror_path = job_dir / "whisper_transcript.txt"
    if not isinstance(segments, list) or not segments or not isinstance(full_text, str) or not mirror_path.is_file():
        return False
    if not all(isinstance(item, dict) and isinstance(item.get("text"), str) for item in segments):
        return False
    try:
        mirror = mirror_path.read_text(encoding="utf-8-sig")
    except OSError:
        return False
    joined = " ".join(str(item["text"]).strip() for item in segments if str(item["text"]).strip())
    return _normalised_text(mirror) == _normalised_text(full_text) == _normalised_text(joined)


def prepare_whisper_json_for_edit(job_dir: Path) -> Path:
    """Verify the active job, safely create a legacy baseline, and return the JSON path."""
    job_dir = Path(job_dir)
    transcript_path = job_dir / "whisper_transcript.json"
    if not transcript_path.is_file():
        raise WhisperJsonEditError("whisper_transcript.json is not ready yet. Run START until Whisper finishes.")
    transcript = _read_json(transcript_path, "whisper_transcript.json")
    _verified_state(job_dir, transcript)
    baseline_path = job_dir / BASELINE_FILENAME
    if baseline_path.is_file():
        _read_json(baseline_path, BASELINE_FILENAME)
    else:
        if not _legacy_transcript_is_unedited(job_dir, transcript):
            raise WhisperJsonEditError(
                "This older job has no edit baseline and its transcript mirrors do not match. "
                "No files were changed; restore the original transcript or create a fresh job before editing."
            )
        _atomic_write_json(baseline_path, transcript)
    return transcript_path


def _validate_structure_and_collect_changes(
    baseline: dict[str, Any], edited: dict[str, Any],
) -> tuple[dict[str, Any], tuple[WhisperJsonChange, ...], str, bool]:
    if set(baseline) != set(edited):
        raise WhisperJsonEditError(
            "Do not add or remove top-level JSON fields. Edit the segment sentence and, if using Replace All, matching words[].text values."
        )
    for key in baseline:
        if key in {"segments", "text", "source_title"}:
            continue
        if baseline[key] != edited[key]:
            raise WhisperJsonEditError(
                f"Only transcript text may be edited. Top-level field {key!r} changed."
            )
    if not isinstance(baseline.get("text"), str) or not isinstance(edited.get("text"), str):
        raise WhisperJsonEditError("The top-level text field must remain a string; the app regenerates it from segment text.")

    base_segments = baseline.get("segments")
    edited_segments = edited.get("segments")
    if not isinstance(base_segments, list) or not base_segments or not isinstance(edited_segments, list):
        raise WhisperJsonEditError("Both transcript JSON files must contain a non-empty segments array.")
    if len(base_segments) != len(edited_segments):
        raise WhisperJsonEditError("Do not add, remove, or reorder Whisper segments; only edit segments[].text.")

    updated = copy.deepcopy(baseline)
    source_title_restored = (
        "source_title" in baseline and edited.get("source_title") != baseline.get("source_title")
    )
    changes: list[WhisperJsonChange] = []
    for index, (base, current) in enumerate(zip(base_segments, edited_segments), 1):
        if not isinstance(base, dict) or not isinstance(current, dict) or set(base) != set(current):
            raise WhisperJsonEditError(f"Whisper segment {index}: do not add/remove fields or change segment structure.")
        for key in base:
            if key in {"text", "words"}:
                continue
            if base[key] != current[key]:
                raise WhisperJsonEditError(
                    f"Whisper segment {index}: field {key!r} changed. Keep IDs and segment start/end unchanged."
                )
        old_text, new_text = base.get("text"), current.get("text")
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise WhisperJsonEditError(f"Whisper segment {index}: text must remain a string.")
        if not new_text.strip():
            raise WhisperJsonEditError(f"Whisper segment {index}: edited text cannot be blank.")

        base_words = base.get("words")
        current_words = current.get("words")
        words_text_changed = False
        if base_words != current_words:
            if not isinstance(base_words, list) or not isinstance(current_words, list):
                raise WhisperJsonEditError(
                    f"Whisper segment {index}: keep the words array and its structure unchanged; only words[].text may change."
                )
            if len(base_words) != len(current_words):
                raise WhisperJsonEditError(
                    f"Whisper segment {index}: do not add, remove, or reorder words; only words[].text may change."
                )
            for word_index, (base_word, current_word) in enumerate(zip(base_words, current_words), 1):
                if (not isinstance(base_word, dict) or not isinstance(current_word, dict)
                        or set(base_word) != set(current_word)):
                    raise WhisperJsonEditError(
                        f"Whisper segment {index}, word {word_index}: do not change word structure or fields."
                    )
                if any(base_word[key] != current_word[key] for key in base_word if key != "text"):
                    raise WhisperJsonEditError(
                        f"Whisper segment {index}, word {word_index}: keep word timestamps and other fields unchanged."
                    )
                if not isinstance(base_word.get("text"), str) or not isinstance(current_word.get("text"), str):
                    raise WhisperJsonEditError(
                        f"Whisper segment {index}, word {word_index}: words[].text must remain a string."
                    )
                words_text_changed = words_text_changed or base_word["text"] != current_word["text"]

        segment_text_changed = old_text != new_text
        if words_text_changed and not segment_text_changed:
            raise WhisperJsonEditError(
                f"Whisper segment {index}: word text changed but segment text did not. "
                "Make the sentence in segments[].text match your word edits."
            )
        if not segment_text_changed:
            continue

        updated_segment = updated["segments"][index - 1]
        updated_segment["text"] = new_text
        word_timing_preserved = _word_text_matches_segment(current_words, new_text)
        if word_timing_preserved:
            # Structural validation above ensures these entries retain the
            # original start/end values; only their word text may differ.
            updated_segment["words"] = copy.deepcopy(current_words)
        else:
            # Edited sentence and word strings disagree. Avoid speaking stale
            # token text; the planner will distribute new tokens over segment start/end.
            updated_segment["words"] = []
        updated_segment["manual_text_edit"] = True
        try:
            start = float(base["start"]) if base.get("start") is not None else None
        except (TypeError, ValueError):
            start = None
        try:
            end = float(base["end"]) if base.get("end") is not None else None
        except (TypeError, ValueError):
            end = None
        changes.append(WhisperJsonChange(
            segment_index=index,
            transcript_id=base.get("id", index - 1),
            start=start,
            end=end,
            old_text=old_text,
            new_text=new_text,
            word_timing_preserved=word_timing_preserved,
        ))

    if not changes:
        return updated, (), str(baseline["text"]), source_title_restored

    transcript_text = " ".join(
        str(segment.get("text") or "").strip()
        for segment in updated["segments"]
        if isinstance(segment, dict) and str(segment.get("text") or "").strip()
    )
    updated["text"] = transcript_text
    return updated, tuple(changes), transcript_text, source_title_restored


def preview_whisper_json_edits(job_dir: Path) -> WhisperJsonPreview:
    job_dir = Path(job_dir)
    transcript_path = job_dir / "whisper_transcript.json"
    baseline_path = job_dir / BASELINE_FILENAME
    if not transcript_path.is_file():
        raise WhisperJsonEditError("whisper_transcript.json is missing. Run START until Whisper finishes.")
    if not baseline_path.is_file():
        raise WhisperJsonEditError(
            "No safe edit baseline exists. Click Open Whisper JSON before editing, then save and click Apply Whisper JSON Edits."
        )
    current_stat = transcript_path.stat()
    baseline_stat = baseline_path.stat()
    edited = _read_json(transcript_path, "whisper_transcript.json")
    baseline = _read_json(baseline_path, BASELINE_FILENAME)
    _verified_state(job_dir, edited)
    updated, changes, transcript_text, source_title_restored = _validate_structure_and_collect_changes(baseline, edited)
    return WhisperJsonPreview(
        updated_transcript=updated,
        transcript_text=transcript_text,
        changes=changes,
        transcript_signature=(current_stat.st_size, current_stat.st_mtime_ns),
        baseline_signature=(baseline_stat.st_size, baseline_stat.st_mtime_ns),
        source_title_restored=source_title_restored,
    )


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            if text and not text.endswith("\n"):
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def apply_whisper_json_edits_to_job(
    job_dir: Path,
    *,
    expected_transcript_signature: tuple[int, int] | None = None,
    expected_baseline_signature: tuple[int, int] | None = None,
) -> WhisperJsonEditResult:
    job_dir = Path(job_dir)
    transcript_path = job_dir / "whisper_transcript.json"
    baseline_path = job_dir / BASELINE_FILENAME
    preview = preview_whisper_json_edits(job_dir)
    if (expected_transcript_signature is not None
            and preview.transcript_signature != expected_transcript_signature):
        raise WhisperJsonEditError("whisper_transcript.json changed after preview. Preview again before applying.")
    if (expected_baseline_signature is not None
            and preview.baseline_signature != expected_baseline_signature):
        raise WhisperJsonEditError("The edit baseline changed after preview. Preview again before applying.")
    if not preview.changes:
        raise WhisperJsonEditError("No segments[].text edits were found; no files were changed.")

    state_path = job_dir / "planner_checkpoint.json"
    state = _verified_state(job_dir, preview.updated_transcript)
    state["context_ready"] = False
    state["translation_ready"] = False
    state["plan_ready"] = False
    transcript_text_path = job_dir / "whisper_transcript.txt"
    backup_dir = job_dir / "whisper_json_edit_backups" / f"before_{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    existed: set[str] = set()
    mutation_started = False
    invalidated: list[str] = []
    try:
        for name in _BACKUP_FILES:
            source = job_dir / name
            if source.is_file():
                shutil.copy2(source, backup_dir / name)
                existed.add(name)

        mutation_started = True
        for name in _INVALIDATED_FILES:
            path = job_dir / name
            if path.is_file():
                path.unlink()
                invalidated.append(name)

        _atomic_write_json(transcript_path, preview.updated_transcript)
        _atomic_write_text(transcript_text_path, preview.transcript_text)
        _atomic_write_json(baseline_path, preview.updated_transcript)
        _atomic_write_json(state_path, state)
    except Exception as exc:
        rollback_errors: list[str] = []
        if mutation_started:
            for name in (*_BACKUP_FILES, "whisper_transcript.json", "whisper_transcript.txt", "planner_checkpoint.json", *_INVALIDATED_FILES):
                target = job_dir / name
                saved = backup_dir / name
                try:
                    if saved.is_file():
                        shutil.copy2(saved, target)
                    elif name not in existed and target.exists():
                        target.unlink(missing_ok=True)
                except Exception as rollback_exc:
                    rollback_errors.append(f"{name}: {rollback_exc}")
        restore_note = f" Rollback warnings: {'; '.join(rollback_errors)}" if rollback_errors else ""
        raise WhisperJsonEditError(
            f"Whisper JSON apply did not complete; original files were restored where possible. "
            f"Backup: {backup_dir}. {exc}.{restore_note}"
        ) from exc

    return WhisperJsonEditResult(preview, backup_dir, tuple(invalidated))
