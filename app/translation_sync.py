"""Explicitly apply manual timestamp_translations.json edits to a cached sync plan.

This module is only called by the user-invoked Apply JSON Edits action. It does
not run as part of the ordinary planner/render path.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


class TranslationSyncError(ValueError):
    """The translation checkpoint cannot be safely mapped to the cached plan."""


@dataclass(frozen=True)
class TranslationChange:
    segment_index: int
    atomic_id: int
    old_text: str
    new_text: str


def _normalise_text(value: Any) -> str:
    if not isinstance(value, str):
        raise TranslationSyncError("A translation value is not text.")
    return re.sub(r"\s+", " ", value).strip()


def build_translation_sync(
    plan: dict[str, Any],
    translation_checkpoint: dict[str, Any],
    *,
    expected_source_fingerprint: str | None = None,
) -> tuple[dict[str, Any], list[TranslationChange], list[int]]:
    """Return an updated plan, per-segment diff, and ignored extra translation IDs.

    The checkpoint's translation items are keyed by stable atomic ID. All active
    plan IDs must be present exactly once; stale extra checkpoint IDs are ignored.
    Only narration/translation fields in the plan are changed.
    """
    if not isinstance(plan, dict) or not isinstance(translation_checkpoint, dict):
        raise TranslationSyncError("The plan and translation checkpoint must both be JSON objects.")
    segments = plan.get("segments")
    items = translation_checkpoint.get("items")
    if not isinstance(segments, list) or not segments:
        raise TranslationSyncError("The cached plan has no segments to update.")
    if not isinstance(items, list):
        raise TranslationSyncError("timestamp_translations.json must contain an 'items' array.")

    for key in ("planner_mode", "segmentation_profile", "translation_direction"):
        plan_value = plan.get(key)
        checkpoint_value = translation_checkpoint.get(key)
        if plan_value is not None and checkpoint_value is not None and plan_value != checkpoint_value:
            raise TranslationSyncError(f"The plan and translation checkpoint disagree on {key}.")

    stored_fingerprint = str(translation_checkpoint.get("source_fingerprint") or "").strip()
    if expected_source_fingerprint and stored_fingerprint and stored_fingerprint != expected_source_fingerprint:
        raise TranslationSyncError(
            "timestamp_translations.json belongs to a different source revision/job; no files were changed."
        )

    plan_by_id: dict[int, tuple[int, dict[str, Any]]] = {}
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            raise TranslationSyncError(f"Plan segment {index} is not a JSON object.")
        try:
            atomic_id = int(segment["atomic_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TranslationSyncError(f"Plan segment {index} has no valid atomic_id.") from exc
        if atomic_id in plan_by_id:
            raise TranslationSyncError(f"The plan contains duplicate atomic ID {atomic_id}.")
        plan_by_id[atomic_id] = (index, segment)

    translations_by_id: dict[int, dict[str, Any]] = {}
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise TranslationSyncError(f"Translation item {index} is not a JSON object.")
        try:
            atomic_id = int(item["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TranslationSyncError(f"Translation item {index} has no valid id.") from exc
        if atomic_id in translations_by_id:
            raise TranslationSyncError(f"timestamp_translations.json contains duplicate ID {atomic_id}.")
        translations_by_id[atomic_id] = item

    missing = sorted(set(plan_by_id) - set(translations_by_id))
    if missing:
        preview = ", ".join(str(value) for value in missing[:12])
        suffix = " …" if len(missing) > 12 else ""
        raise TranslationSyncError(
            f"The translation checkpoint is missing {len(missing)} active plan ID(s): {preview}{suffix}. "
            "No files were changed."
        )

    updated = copy.deepcopy(plan)
    changes: list[TranslationChange] = []
    for atomic_id, (segment_index, segment) in plan_by_id.items():
        item = translations_by_id[atomic_id]
        new_text = _normalise_text(item.get("translation"))
        if not new_text:
            raise TranslationSyncError(f"Translation ID {atomic_id} is empty; no files were changed.")

        checkpoint_source = _normalise_text(item.get("source_text", "")) if item.get("source_text") is not None else ""
        plan_source = _normalise_text(segment.get("source_text", "")) if segment.get("source_text") is not None else ""
        fingerprint_verified = bool(expected_source_fingerprint and stored_fingerprint == expected_source_fingerprint)
        if checkpoint_source and plan_source and checkpoint_source != plan_source and not fingerprint_verified:
            raise TranslationSyncError(
                f"Source text does not match for ID {atomic_id}; this may be the wrong or stale checkpoint. "
                "No files were changed."
            )

        old_text = _normalise_text(segment.get("narration", ""))
        if old_text == new_text:
            continue
        target = updated["segments"][segment_index - 1]
        target["narration"] = new_text
        target["translation"] = new_text
        changes.append(TranslationChange(segment_index, atomic_id, old_text, new_text))

    extra_ids = sorted(set(translations_by_id) - set(plan_by_id))
    return updated, changes, extra_ids


def write_synced_plan(plan_path: Path, updated_plan: dict[str, Any]) -> Path:
    """Back up the old cached plan, then atomically replace it with the synced plan."""
    plan_path = Path(plan_path)
    if not plan_path.is_file():
        raise TranslationSyncError(f"Cached plan not found: {plan_path}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_path = plan_path.with_name(f"{plan_path.stem}.before_json_sync_{stamp}{plan_path.suffix}")
    temp_path: Path | None = None
    shutil.copy2(plan_path, backup_path)
    try:
        fd, temp_name = tempfile.mkstemp(prefix=f".{plan_path.name}.", suffix=".tmp", dir=plan_path.parent)
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(updated_plan, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, plan_path)
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise
    return backup_path
