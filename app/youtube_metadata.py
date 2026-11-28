from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_CHARS = 5_000
MAX_DESCRIPTION_BYTES = 5_000
MAX_TAG_CHARS = 500
BRAND_SUFFIX = " (Retold by GMR)"
CHAPTER_HEADING = "အချိန်အလိုက် ဇာတ်လမ်းအပိုင်းများ"
GENERIC_FALLBACK_TITLE = "မထင်မှတ်သော ခရီး"
GENERIC_FALLBACK_DESCRIPTION = (
    "မထင်မှတ်ထားတဲ့ အလှည့်အပြောင်းတွေ၊ ဖုံးကွယ်ထားတဲ့ အမှန်တရားတွေနဲ့ စိတ်ဝင်စားဖွယ် ဇာတ်လမ်းတစ်ပုဒ်ကို "
    "Good Movie Retold မှာ မြန်မာဘာသာနဲ့ ပြန်လည်ခံစားနိုင်ပါတယ်။ ဇာတ်လမ်းရဲ့ နောက်ကွယ်မှာ ဘာတွေ စောင့်ကြိုနေမလဲဆိုတာ "
    "အစအဆုံး လိုက်ကြည့်လိုက်ပါ။\n\nဤဗီဒီယိုတွင် ဇာတ်လမ်းအကြောင်းအရာကို ပြန်လည်တင်ဆက်ထားပါသည်။"
)
CHAPTER_FILL_TITLES = (
    "A Quiet Beginning", "The First Shadow", "Into the Unknown", "Hidden Currents",
    "Fading Echoes", "Unseen Threads", "The Final Turn", "Beyond the Silence",
)


def format_chapter_timestamp(seconds: float) -> str:
    value = max(0, int(float(seconds)))
    hours, remainder = divmod(value, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _target_output_chapters(duration: float) -> int:
    seconds = max(0.0, float(duration or 0.0))
    if seconds < 120.0:
        return 0
    return max(6, min(8, int((seconds + 119.0) // 120.0)))


def _title_words(title: str) -> int:
    return len([word for word in str(title or "").strip().split() if word])


def _has_burmese(text: str) -> bool:
    return bool(re.search(r"[\u1000-\u109F]", str(text or "")))


def has_duplicate_chapter_titles(chapters: Any) -> bool:
    if not isinstance(chapters, list):
        return False
    seen: set[str] = set()
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        title = re.sub(r"\s+", " ", str(chapter.get("title") or "")).strip().casefold()
        if title and title in seen:
            return True
        if title:
            seen.add(title)
    return False


def validate_chapters(chapters: list[dict[str, Any]], *, require_youtube: bool = True) -> None:
    if not isinstance(chapters, list):
        raise ValueError("Chapters must be a list.")
    if require_youtube and len(chapters) < 3:
        raise ValueError("YouTube manual chapters need at least three timestamped chapters.")
    previous = -1.0
    seen_titles: set[str] = set()
    for index, chapter in enumerate(chapters):
        if not isinstance(chapter, dict):
            raise ValueError(f"Chapter {index + 1} is not an object.")
        try:
            start = float(chapter.get("start_seconds", chapter.get("start", 0.0)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Chapter {index + 1} has an invalid start time.") from exc
        title = str(chapter.get("title") or "").strip()
        if not title or _title_words(title) > 3:
            raise ValueError(f"Chapter {index + 1} needs a title of one to three words.")
        folded_title = re.sub(r"\s+", " ", title).casefold()
        if folded_title in seen_titles:
            raise ValueError(f"Chapter titles must be distinct; {title!r} is repeated.")
        seen_titles.add(folded_title)
        if index == 0 and require_youtube and start != 0:
            raise ValueError("The first YouTube chapter must begin at 00:00.")
        if start <= previous:
            raise ValueError("Chapter timestamps must be in strictly ascending order.")
        if index and start - previous < 10:
            raise ValueError("Every YouTube chapter must be at least 10 seconds long.")
        previous = start


def format_chapter_block(chapters: list[dict[str, Any]]) -> str:
    if not chapters:
        return ""
    lines = []
    for chapter in chapters:
        timestamp = str(chapter.get("timestamp") or format_chapter_timestamp(
            float(chapter.get("start_seconds", chapter.get("start", 0.0)))))
        lines.append(f"{timestamp} {str(chapter.get('title') or '').strip()}")
    return CHAPTER_HEADING + "\n" + "\n".join(lines)


def normalize_hashtags(raw: Any, *, maximum: int = 3) -> list[str]:
    if isinstance(raw, str):
        rows = re.split(r"[\s,]+", raw.strip())
    elif isinstance(raw, list):
        rows = raw
    else:
        rows = []
    hashtags: list[str] = []
    for value in rows:
        tag = re.sub(r"\s+", "", str(value or "")).strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = "#" + tag
        if len(tag) < 2 or tag == "#" or tag in hashtags:
            continue
        if len(tag) > 64:
            continue
        hashtags.append(tag)
        if len(hashtags) >= max(1, int(maximum)):
            break
    return hashtags


def is_generic_fallback_metadata(metadata: dict[str, Any]) -> bool:
    """Identify the exact stock copy used when story-specific metadata generation fails."""
    title = " ".join(str(metadata.get("title") or "").split())
    if title.endswith(BRAND_SUFFIX):
        title = title[:-len(BRAND_SUFFIX)].rstrip()
    body = str(metadata.get("description_body") or "").strip()
    if not body:
        body = str(metadata.get("description") or "").strip()
        body = body.split("\n\n" + CHAPTER_HEADING, 1)[0].strip()
    normalize = lambda value: re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    return normalize(title) == normalize(GENERIC_FALLBACK_TITLE) and normalize(body) == normalize(GENERIC_FALLBACK_DESCRIPTION)


def merge_reviewed_localizations(draft_metadata: dict[str, Any], saved_metadata: dict[str, Any]) -> dict[str, Any]:
    """Keep fresh generated localizations when old jobs contain only an unreviewed empty map."""
    merged = dict(draft_metadata)
    saved = saved_metadata.get("localizations")
    if isinstance(saved, dict) and (bool(saved) or saved_metadata.get("localizations_reviewed") is True):
        merged["localizations"] = dict(saved)
    return merged


def official_title_candidates(metadata: dict[str, Any]) -> list[str]:
    raw = metadata.get("excluded_movie_titles") or metadata.get("official_movie_titles") or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    candidates: list[str] = []
    for value in raw:
        title = re.sub(r"\s+", " ", str(value or "")).strip(" \t\r\n\"'“”‘’")
        if len(title) >= 3 and title.casefold() not in {item.casefold() for item in candidates}:
            candidates.append(title)
    return candidates


def _public_text_parts(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [part for nested in value.values() for part in _public_text_parts(nested)]
    if isinstance(value, (list, tuple)):
        return [part for nested in value for part in _public_text_parts(nested)]
    return [] if value is None else [str(value)]


def validate_public_copy_excludes_official_titles(metadata: dict[str, Any], fields: dict[str, Any] | None = None) -> None:
    candidates = official_title_candidates(metadata)
    if not candidates:
        return
    public = fields or {
        "title": metadata.get("title"),
        "description": metadata.get("description_body"),
        "tags": metadata.get("tags"),
        "hashtags": metadata.get("hashtags"),
        "thumbnail hook": metadata.get("thumbnail_hook"),
        "chapters": [row.get("title", "") for row in metadata.get("chapters", []) if isinstance(row, dict)],
        "localizations": metadata.get("localizations"),
    }
    text = re.sub(
        r"\s+", " ", " ".join(part for value in public.values() for part in _public_text_parts(value))
    ).casefold()
    tag_fields = [public.get("tags"), public.get("hashtags")]
    tag_values = [str(item) for value in tag_fields for item in (value if isinstance(value, list) else [value]) if item]
    compact_tags = [re.sub(r"[^a-z0-9\u1000-\u109f]+", "", item.casefold()) for item in tag_values]
    found = []
    for title in candidates:
        folded = title.casefold()
        if folded in text:
            found.append(title)
            continue
        compact = re.sub(r"[^a-z0-9\u1000-\u109f]+", "", folded)
        if compact and any(
            tag == compact or (len(compact) >= 8 and tag.startswith(compact))
            for tag in compact_tags
        ):
            found.append(title)
    if found:
        matches = ", ".join(repr(title[:80]) for title in found[:5])
        raise ValueError(
            "Official movie name must not appear in public title, description, hashtags, tags, "
            f"chapter names, or thumbnail text. Matched candidate(s): {matches}"
        )


def build_description(description_body: str, chapters: list[dict[str, Any]], hashtags: Any = None) -> str:
    body = str(description_body or "").strip()
    block = format_chapter_block(chapters)
    result = (body + "\n\n" if body and block else body) + block
    hashtag_block = " ".join(normalize_hashtags(hashtags))
    if hashtag_block:
        result = (result + "\n\n" if result else "") + hashtag_block
    if len(result) > MAX_DESCRIPTION_CHARS:
        raise ValueError(
            f"YouTube description is {len(result)} characters; "
            f"the maximum is {MAX_DESCRIPTION_CHARS}. Shorten the Burmese description."
        )
    if len(result.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
        raise ValueError(
            f"YouTube description exceeds the YouTube Data API {MAX_DESCRIPTION_BYTES}-byte UTF-8 limit. "
            "Shorten the Burmese description so chapter links and hashtags still fit."
        )
    return result


def build_localized_description(description_body: str, chapters: list[dict[str, Any]], language: str) -> str:
    body = str(description_body or "").strip()
    if chapters:
        heading = "Story chapters" if str(language).lower().startswith("en") else CHAPTER_HEADING
        lines = []
        for chapter in chapters:
            timestamp = str(chapter.get("timestamp") or format_chapter_timestamp(
                float(chapter.get("start_seconds", chapter.get("start", 0.0)))))
            lines.append(f"{timestamp} {str(chapter.get('title') or '').strip()}")
        block = heading + "\n" + "\n".join(lines)
        result = (body + "\n\n" if body else "") + block
    else:
        result = body
    if len(result) > MAX_DESCRIPTION_CHARS:
        raise ValueError(f"Localized description exceeds YouTube's {MAX_DESCRIPTION_CHARS}-character limit.")
    if len(result.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
        raise ValueError(
            f"Localized description exceeds the YouTube Data API {MAX_DESCRIPTION_BYTES}-byte UTF-8 limit."
        )
    return result


def _build_localizations(raw: Any, chapters: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Localized metadata must be an object keyed by language tag.")
    result: dict[str, dict[str, str]] = {}
    for language, details in raw.items():
        locale = str(language or "").strip()
        if not isinstance(details, dict):
            raise ValueError(f"Localization {locale!r} must be an object.")
        title = " ".join(str(details.get("title") or "").split())
        body = str(details.get("description_body") or "").strip()
        description = str(details.get("description") or "").strip()
        if not title and not body and not description:
            continue
        if not title or not (body or description):
            raise ValueError(f"Localization {locale!r} needs both a title and a description.")
        if not title.endswith(BRAND_SUFFIX):
            title = title.rstrip() + BRAND_SUFFIX
        if len(title) > MAX_TITLE_CHARS:
            raise ValueError(f"Localized title exceeds YouTube's {MAX_TITLE_CHARS}-character limit.")
        if body:
            description = build_localized_description(body, chapters, locale)
        if len(description) > MAX_DESCRIPTION_CHARS:
            raise ValueError(f"Localized description exceeds YouTube's {MAX_DESCRIPTION_CHARS}-character limit.")
        if len(description.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
            raise ValueError(
                f"Localized description exceeds the YouTube Data API {MAX_DESCRIPTION_BYTES}-byte UTF-8 limit."
            )
        result[locale] = {"title": title, "description": description}
    return result


def _bounded_tags(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    tags: list[str] = []
    cost = 0
    for item in raw:
        tag = re.sub(r"\s+", " ", str(item or "")).strip()
        if not tag or tag in tags:
            continue
        added = len(tag) + (1 if tags else 0)
        if cost + added > MAX_TAG_CHARS:
            continue
        tags.append(tag)
        cost += added
    return tags


def map_chapters_to_timing(
    draft_chapters: list[dict[str, Any]],
    timing: list[dict[str, Any]],
    *,
    edited_chapters: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Map source IDs to current output time; return YouTube rows and on-screen events."""
    by_id: dict[int, dict[str, Any]] = {}
    for row in timing:
        try:
            uid = int(row.get("source_unit_id"))
        except (TypeError, ValueError):
            continue
        if uid not in by_id:
            by_id[uid] = row
    requested = edited_chapters if edited_chapters is not None else draft_chapters
    chosen = []
    seen: set[int] = set()
    for chapter in requested or []:
        if not isinstance(chapter, dict):
            continue
        try:
            uid = int(chapter.get("start_id"))
            row = by_id[uid]
            start = max(0.0, float(row.get("audio_start", 0.0)))
        except (TypeError, ValueError, KeyError):
            continue
        title = re.sub(r"\s+", " ", str(chapter.get("title") or "")).strip()
        if not title or len(title.split()) > 3 or uid in seen:
            continue
        chosen.append({"start_id": uid, "title": title, "overlay_start_seconds": round(start, 3)})
        seen.add(uid)
    chosen.sort(key=lambda row: (row["overlay_start_seconds"], row["start_id"]))
    if not chosen:
        return [], []
    result: list[dict[str, Any]] = []
    last_youtube_start = 0.0
    for index, row in enumerate(chosen):
        actual = float(row["overlay_start_seconds"])
        youtube_start = 0.0 if index == 0 else actual
        if result and youtube_start - last_youtube_start < 10.0:
            continue
        result.append({
            "start_id": int(row["start_id"]),
            "title": row["title"],
            "start_seconds": round(youtube_start, 3),
            "overlay_start_seconds": round(actual, 3),
            "timestamp": "00:00" if not result else format_chapter_timestamp(youtube_start),
        })
        last_youtube_start = youtube_start
    total_duration = max(
        (float(row.get("audio_end", row.get("audio_start", 0.0)) or 0.0) for row in timing),
        default=0.0,
    )
    target = _target_output_chapters(total_duration)
    result = result[:8]
    while target and result and len(result) < target:
        ordered_result = sorted(result, key=lambda row: float(row["overlay_start_seconds"]))
        used_ids = {int(row["start_id"]) for row in result}
        used_titles = {str(row.get("title") or "").casefold() for row in result}
        gaps: list[tuple[float, float, int, float]] = []
        for index, chapter in enumerate(ordered_result):
            left = float(chapter["overlay_start_seconds"])
            right = (float(ordered_result[index + 1]["overlay_start_seconds"])
                     if index + 1 < len(ordered_result) else total_duration)
            if right - left < 20.0:
                continue
            midpoint = (left + right) / 2.0
            candidates = []
            for uid, row in by_id.items():
                if uid in used_ids:
                    continue
                try:
                    start = float(row.get("audio_start", 0.0))
                except (TypeError, ValueError):
                    continue
                if start - left >= 10.0 and right - start >= 10.0:
                    candidates.append((uid, start))
            if candidates:
                uid, start = min(candidates, key=lambda item: (abs(item[1] - midpoint), item[1]))
                gaps.append((right - left, midpoint, uid, start))
        if not gaps:
            break
        _width, _midpoint, uid, start = max(gaps, key=lambda item: item[0])
        title = next((name for name in CHAPTER_FILL_TITLES if name.casefold() not in used_titles), None)
        if title is None:
            break
        result.append({
            "start_id": uid, "title": title, "start_seconds": round(start, 3),
            "overlay_start_seconds": round(start, 3), "timestamp": format_chapter_timestamp(start),
        })
    result.sort(key=lambda row: (float(row["overlay_start_seconds"]), int(row["start_id"])))
    for index, row in enumerate(result):
        youtube_start = 0.0 if index == 0 else float(row["overlay_start_seconds"])
        row["start_seconds"] = round(youtube_start, 3)
        row["timestamp"] = "00:00" if index == 0 else format_chapter_timestamp(youtube_start)
    if len(result) < 3:
        return [], []
    events = []
    for index, row in enumerate(result):
        next_start = float(result[index + 1]["overlay_start_seconds"]) if index + 1 < len(result) else None
        duration = 3.2 if next_start is None else max(1.4, min(3.2, next_start - float(row["overlay_start_seconds"])))
        events.append({"title": row["title"], "start_seconds": row["overlay_start_seconds"],
                       "duration_seconds": round(duration, 3)})
    return result, events


def metadata_to_manifest(
    metadata: dict[str, Any],
    *,
    video_path: str | Path,
    job_key: str,
    captions_path: str | Path | None = None,
) -> dict[str, Any]:
    title = str(metadata.get("title") or "").strip()
    if not title:
        raise ValueError("YouTube title cannot be empty.")
    if not _has_burmese(title):
        raise ValueError("YouTube title must include Burmese text; natural English words are allowed too.")
    if not title.endswith(BRAND_SUFFIX):
        title = title.rstrip() + BRAND_SUFFIX
    if len(title) > MAX_TITLE_CHARS:
        raise ValueError(f"YouTube title exceeds {MAX_TITLE_CHARS} characters after the GMR suffix.")
    validate_public_copy_excludes_official_titles(metadata, {
        "title": title,
        "description": metadata.get("description_body"),
        "tags": metadata.get("tags"),
        "hashtags": metadata.get("hashtags"),
        "thumbnail hook": metadata.get("thumbnail_hook"),
        "chapters": [row.get("title", "") for row in metadata.get("chapters", []) if isinstance(row, dict)],
        "localizations": metadata.get("localizations"),
    })
    chapters = list(metadata.get("chapters") or [])
    validate_chapters(chapters, require_youtube=bool(chapters))
    localizations = _build_localizations(metadata.get("localizations"), chapters)
    description_body = str(metadata.get("description_body") or "").strip()
    if not description_body:
        raise ValueError("Burmese YouTube description cannot be empty.")
    if not _has_burmese(description_body):
        raise ValueError("YouTube description must include Burmese text.")
    description = build_description(description_body, chapters, metadata.get("hashtags"))
    tags = _bounded_tags(metadata.get("tags"))
    key = str(metadata.get("idempotency_key") or job_key or "").strip()
    if not key:
        key = hashlib.sha256(str(Path(video_path).resolve()).encode("utf-8")).hexdigest()
    manifest = dict(metadata.get("review_fields") or {})
    manifest.update({
        "idempotency_key": key[:160],
        "video_path": str(Path(video_path).resolve()),
        "title": title,
        "description": description,
        "tags": tags,
        "category_id": str(metadata.get("category_id") or "1"),
        "default_language": "my",
        "localizations": localizations,
        "privacy_status": str(manifest.get("privacy_status") or "private"),
        "publish_at": manifest.get("publish_at"),
        "notify_subscribers": bool(manifest.get("notify_subscribers", False)),
        "made_for_kids": manifest.get("made_for_kids"),
        "contains_synthetic_media": manifest.get("contains_synthetic_media"),
        "rights_reviewed": bool(manifest.get("rights_reviewed", False)),
        "ai_disclosure_reviewed": bool(manifest.get("ai_disclosure_reviewed", False)),
        "thumbnail_path": str(Path(metadata.get("thumbnail_path")).resolve())
        if metadata.get("thumbnail_path") else manifest.get("thumbnail_path"),
        "captions_path": str(Path(captions_path).resolve()) if captions_path else manifest.get("captions_path"),
        "caption_language": str(manifest.get("caption_language") or "my"),
        "caption_name": str(manifest.get("caption_name") or "Burmese captions"),
        "playlist_id": manifest.get("playlist_id"),
    })
    return manifest


def write_publication_files(
    job_dir: str | Path,
    metadata: dict[str, Any],
    *,
    video_path: str | Path,
    job_key: str,
    chapters: list[dict[str, Any]],
    captions_path: str | Path | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    root = Path(job_dir)
    root.mkdir(parents=True, exist_ok=True)
    metadata_path = root / "youtube_metadata.json"
    manifest_path = root / "youtube_upload_manifest.json"
    saved = dict(metadata)
    saved["title"] = str(saved.get("title") or "").strip()
    if not saved["title"].endswith(BRAND_SUFFIX):
        saved["title"] = saved["title"].rstrip() + BRAND_SUFFIX
    saved["chapters"] = [dict(item) for item in chapters]
    saved["final_video_path"] = str(Path(video_path).resolve())
    saved.setdefault("review_fields", {})
    manifest = metadata_to_manifest(saved, video_path=video_path, job_key=job_key, captions_path=captions_path)
    saved["description"] = manifest["description"]
    metadata_path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata_path, manifest_path, manifest


def retarget_manifest(manifest_path: str | Path, video_path: str | Path,
                      captions_path: str | Path | None = None) -> None:
    path = Path(manifest_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["video_path"] = str(Path(video_path).resolve())
    if captions_path:
        data["captions_path"] = str(Path(captions_path).resolve())
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
