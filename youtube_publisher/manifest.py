from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

MAX_VIDEO_BYTES = 256 * 1024**3
MAX_THUMBNAIL_BYTES = 50 * 1024**2
MAX_CAPTION_BYTES = 100 * 1024**2
MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_CHARS = 5_000
MAX_DESCRIPTION_BYTES = 5_000
MAX_TAG_CHARS = 500
LANGUAGE_RE = re.compile(r"^[A-Za-z0-9-]{2,35}$")


class ManifestValidationError(ValueError):
    """Raised when an upload manifest or one of its media paths is unsafe/invalid."""

    def __init__(self, messages: str | Iterable[str]):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("; ".join(self.messages))


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def configured_allowed_roots(override: Iterable[str | Path] | None = None) -> tuple[Path, ...]:
    if override is not None:
        raw_roots = [Path(item).expanduser() for item in override]
    else:
        setting = os.getenv("YOUTUBE_ALLOWED_ROOTS", "").strip()
        if setting:
            raw_roots = [Path(item.strip()).expanduser() for item in setting.split(os.pathsep) if item.strip()]
        else:
            raw_roots = [project_root() / "jobs"]
    return tuple(path.resolve(strict=False) for path in raw_roots)


def _is_within(path: Path, roots: Iterable[Path]) -> bool:
    candidate = os.path.normcase(str(path.resolve(strict=False)))
    for root in roots:
        root_text = os.path.normcase(str(root.resolve(strict=False)))
        try:
            if os.path.commonpath([candidate, root_text]) == root_text:
                return True
        except ValueError:
            continue
    return False


def validate_media_path(
    raw_path: str | Path,
    *,
    kind: str,
    base_dir: str | Path | None = None,
    allowed_roots: Iterable[str | Path] | None = None,
) -> Path:
    """Resolve a media path and restrict it to the configured job/output roots."""
    if kind not in {"video", "thumbnail", "caption"}:
        raise ValueError(f"Unsupported media kind: {kind}")
    path = Path(raw_path).expanduser()
    if not path.is_absolute() and base_dir is not None:
        path = Path(base_dir) / path
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ManifestValidationError(f"{kind} file does not exist: {raw_path}") from exc
    if not path.is_file():
        raise ManifestValidationError(f"{kind} path is not a file: {path}")

    roots = configured_allowed_roots(allowed_roots)
    if not roots or not _is_within(path, roots):
        roots_text = ", ".join(str(root) for root in roots) or "(none configured)"
        raise ManifestValidationError(
            f"{kind} file is outside YOUTUBE_ALLOWED_ROOTS: {path}. Allowed: {roots_text}"
        )

    size = path.stat().st_size
    if size <= 0:
        raise ManifestValidationError(f"{kind} file is empty: {path}")
    if kind == "video" and size > MAX_VIDEO_BYTES:
        raise ManifestValidationError("Video exceeds YouTube's documented 256 GB upload limit.")
    if kind == "thumbnail":
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            raise ManifestValidationError("Thumbnail must be a JPEG or PNG image.")
        if size > MAX_THUMBNAIL_BYTES:
            raise ManifestValidationError("Thumbnail exceeds YouTube's documented 50 MB limit.")
    if kind == "caption":
        if path.suffix.lower() not in {".srt", ".vtt", ".sbv", ".ttml", ".xml"}:
            raise ManifestValidationError("Caption file must use .srt, .vtt, .sbv, .ttml, or .xml.")
        if size > MAX_CAPTION_BYTES:
            raise ManifestValidationError("Caption file exceeds YouTube's documented 100 MB limit.")
    return path


def canonical_burmese_srt_path(video_path: str | Path) -> Path:
    """Return the final narration SRT paired with a rendered Recap video."""
    video = Path(video_path).expanduser().resolve(strict=False)
    return video.parent / "SRT_for_upload" / f"{video.stem}.srt"


def _require_text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ManifestValidationError(f"{field} must be text.")
    result = value.strip()
    if not allow_empty and not result:
        raise ManifestValidationError(f"{field} cannot be empty.")
    return result


def _require_bool(value: Any, field: str, *, allow_none: bool = False) -> bool | None:
    if allow_none and value is None:
        return None
    if type(value) is not bool:
        raise ManifestValidationError(f"{field} must be true, false, or null when not yet reviewed.")
    return value


def _validate_language(value: Any, field: str, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    language = _require_text(value, field)
    if not LANGUAGE_RE.fullmatch(language):
        raise ManifestValidationError(f"{field} must be a valid language tag such as 'my' or 'en-US'.")
    return language


def _validate_localizations(value: Any) -> dict[str, dict[str, str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ManifestValidationError("localizations must be an object keyed by language tag.")
    result: dict[str, dict[str, str]] = {}
    for language, details in value.items():
        _validate_language(language, "localizations language")
        if not isinstance(details, dict):
            raise ManifestValidationError(f"localizations[{language}] must be an object.")
        item: dict[str, str] = {}
        for field in ("title", "description"):
            if field in details:
                text = _require_text(details[field], f"localizations[{language}].{field}", allow_empty=(field == "description"))
                limit = MAX_TITLE_CHARS if field == "title" else MAX_DESCRIPTION_CHARS
                if len(text) > limit:
                    raise ManifestValidationError(f"localizations[{language}].{field} exceeds {limit} characters.")
                if field == "description" and len(text.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
                    raise ManifestValidationError(
                        f"localizations[{language}].description exceeds YouTube's {MAX_DESCRIPTION_BYTES}-byte UTF-8 limit."
                    )
                item[field] = text
        if not item.get("title"):
            raise ManifestValidationError(f"localizations[{language}] needs a title.")
        result[language] = item
    return result


@dataclass(frozen=True)
class UploadManifest:
    idempotency_key: str
    video_path: Path
    title: str
    description: str
    category_id: str
    privacy_status: str
    tags: tuple[str, ...]
    default_language: str | None
    localizations: dict[str, dict[str, str]]
    notify_subscribers: bool
    made_for_kids: bool | None
    contains_synthetic_media: bool | None
    rights_reviewed: bool
    ai_disclosure_reviewed: bool
    publish_at: str | None
    thumbnail_path: Path | None
    captions_path: Path | None
    caption_language: str | None
    caption_name: str
    playlist_id: str | None

    @classmethod
    def from_mapping(
        cls,
        raw: Mapping[str, Any],
        *,
        base_dir: str | Path,
        allowed_roots: Iterable[str | Path] | None = None,
    ) -> "UploadManifest":
        if not isinstance(raw, Mapping):
            raise ManifestValidationError("Manifest root must be a JSON object.")
        required = {
            "idempotency_key", "video_path", "title", "description", "category_id",
            "privacy_status", "notify_subscribers", "made_for_kids",
            "contains_synthetic_media", "rights_reviewed", "ai_disclosure_reviewed",
        }
        missing = sorted(required - set(raw))
        if missing:
            raise ManifestValidationError([f"Missing required field: {name}" for name in missing])
        supported = required | {
            "tags", "default_language", "localizations", "publish_at", "thumbnail_path",
            "captions_path", "caption_language", "caption_name", "playlist_id",
        }
        unknown = sorted(set(raw) - supported)
        if unknown:
            raise ManifestValidationError([f"Unknown manifest field: {name}" for name in unknown])

        job_key = _require_text(raw["idempotency_key"], "idempotency_key")
        if len(job_key) > 160:
            raise ManifestValidationError("idempotency_key must be at most 160 characters.")

        video = validate_media_path(
            raw["video_path"], kind="video", base_dir=base_dir, allowed_roots=allowed_roots
        )
        title = _require_text(raw["title"], "title")
        if len(title) > MAX_TITLE_CHARS:
            raise ManifestValidationError(f"title exceeds YouTube's {MAX_TITLE_CHARS}-character limit.")
        description = _require_text(raw["description"], "description", allow_empty=True)
        if len(description) > MAX_DESCRIPTION_CHARS:
            raise ManifestValidationError(f"description exceeds YouTube's {MAX_DESCRIPTION_CHARS}-character limit.")
        if len(description.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
            raise ManifestValidationError(
                f"description exceeds YouTube's {MAX_DESCRIPTION_BYTES}-byte UTF-8 API limit."
            )

        category_id = _require_text(raw["category_id"], "category_id")
        if not category_id.isdigit():
            raise ManifestValidationError("category_id must be a numeric YouTube category ID.")
        privacy = _require_text(raw["privacy_status"], "privacy_status").lower()
        if privacy not in {"private", "unlisted", "public"}:
            raise ManifestValidationError("privacy_status must be private, unlisted, or public.")

        tags_raw = raw.get("tags", [])
        if not isinstance(tags_raw, list) or any(not isinstance(tag, str) for tag in tags_raw):
            raise ManifestValidationError("tags must be a list of text values.")
        tags = tuple(tag.strip() for tag in tags_raw if tag.strip())
        if sum(len(tag) for tag in tags) + max(0, len(tags) - 1) > MAX_TAG_CHARS:
            raise ManifestValidationError(f"Combined tags exceed YouTube's {MAX_TAG_CHARS}-character limit.")

        default_language = _validate_language(raw.get("default_language", "my"), "default_language", allow_none=True)
        localizations = _validate_localizations(raw.get("localizations", {}))
        if localizations and not default_language:
            raise ManifestValidationError("default_language is required when localizations are provided.")

        notify = _require_bool(raw["notify_subscribers"], "notify_subscribers")
        made_for_kids = _require_bool(raw["made_for_kids"], "made_for_kids", allow_none=True)
        contains_synthetic = _require_bool(raw["contains_synthetic_media"], "contains_synthetic_media", allow_none=True)
        rights_reviewed = _require_bool(raw["rights_reviewed"], "rights_reviewed")
        ai_reviewed = _require_bool(raw["ai_disclosure_reviewed"], "ai_disclosure_reviewed")

        publish_at = raw.get("publish_at")
        if publish_at is not None:
            publish_at = _require_text(publish_at, "publish_at")
            try:
                publish_time = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ManifestValidationError("publish_at must be an RFC 3339/ISO 8601 timestamp with a timezone.") from exc
            if publish_time.tzinfo is None:
                raise ManifestValidationError("publish_at must include a timezone, for example +00:00 or Z.")
            if publish_time <= datetime.now(timezone.utc):
                raise ManifestValidationError("publish_at must be in the future.")
            if privacy != "private":
                raise ManifestValidationError("Scheduled publication requires privacy_status='private'.")

        thumbnail_raw = raw.get("thumbnail_path")
        thumbnail = None if thumbnail_raw in (None, "") else validate_media_path(
            thumbnail_raw, kind="thumbnail", base_dir=base_dir, allowed_roots=allowed_roots
        )
        caption_language = _validate_language(raw.get("caption_language", "my"), "caption_language", allow_none=True)
        captions_raw = raw.get("captions_path")
        if caption_language == "my":
            canonical_caption = canonical_burmese_srt_path(video)
            if canonical_caption.is_file():
                # The final-video SRT is authoritative even if an older manifest
                # still points to a stale or manually selected caption file.
                captions = validate_media_path(
                    canonical_caption, kind="caption", base_dir=base_dir, allowed_roots=allowed_roots
                )
            elif captions_raw not in (None, ""):
                raise ManifestValidationError(
                    "Burmese captions must use the final video's matching SRT at "
                    f"{canonical_caption}; that canonical file is missing, so no other SRT will be uploaded."
                )
            else:
                captions = None
        else:
            captions = None if captions_raw in (None, "") else validate_media_path(
                captions_raw, kind="caption", base_dir=base_dir, allowed_roots=allowed_roots
            )
        caption_name = _require_text(raw.get("caption_name", "Burmese captions"), "caption_name")
        if len(caption_name) > 150:
            raise ManifestValidationError("caption_name must be at most 150 characters.")
        playlist_id = raw.get("playlist_id")
        if playlist_id is not None:
            playlist_id = _require_text(playlist_id, "playlist_id")

        return cls(
            idempotency_key=job_key,
            video_path=video,
            title=title,
            description=description,
            category_id=category_id,
            privacy_status=privacy,
            tags=tags,
            default_language=default_language,
            localizations=localizations,
            notify_subscribers=notify,
            made_for_kids=made_for_kids,
            contains_synthetic_media=contains_synthetic,
            rights_reviewed=rights_reviewed,
            ai_disclosure_reviewed=ai_reviewed,
            publish_at=publish_at,
            thumbnail_path=thumbnail,
            captions_path=captions,
            caption_language=caption_language,
            caption_name=caption_name,
            playlist_id=playlist_id,
        )

    @property
    def upload_blockers(self) -> list[str]:
        blockers: list[str] = []
        if not self.rights_reviewed:
            blockers.append("Rights/copyright review has not been confirmed.")
        if not self.ai_disclosure_reviewed:
            blockers.append("The AI/altered-content disclosure decision has not been reviewed.")
        if self.made_for_kids is None:
            blockers.append("The made-for-kids audience setting needs an explicit decision.")
        if self.contains_synthetic_media is None:
            blockers.append("The synthetic/altered-content setting needs an explicit decision.")
        return blockers

    def to_youtube_resource(self) -> dict[str, Any]:
        snippet: dict[str, Any] = {
            "title": self.title,
            "description": self.description,
            "categoryId": self.category_id,
            "tags": list(self.tags),
        }
        if self.default_language:
            snippet["defaultLanguage"] = self.default_language
        if self.localizations:
            snippet["defaultLanguage"] = self.default_language
        status: dict[str, Any] = {"privacyStatus": self.privacy_status}
        if self.made_for_kids is not None:
            status["selfDeclaredMadeForKids"] = self.made_for_kids
        if self.contains_synthetic_media is not None:
            status["containsSyntheticMedia"] = self.contains_synthetic_media
        if self.publish_at:
            status["publishAt"] = self.publish_at
        resource = {"snippet": snippet, "status": status}
        if self.localizations:
            resource["localizations"] = self.localizations
        return resource

    def preview(self) -> dict[str, Any]:
        return {
            "idempotency_key": self.idempotency_key,
            "video_path": str(self.video_path),
            "video_size_bytes": self.video_path.stat().st_size,
            "title": self.title,
            "description": self.description,
            "tags": list(self.tags),
            "category_id": self.category_id,
            "default_language": self.default_language,
            "spoken_audio_language": self.default_language or "my",
            "spoken_audio_language_note": (
                "The publisher writes snippet.defaultLanguage for metadata text during videos.insert, then "
                "sets snippet.defaultAudioLanguage with a follow-up videos.update after reading and preserving "
                "the current snippet fields."
            ),
            "localizations": self.localizations,
            "privacy_status": self.privacy_status,
            "publish_at": self.publish_at,
            "notify_subscribers": self.notify_subscribers,
            "made_for_kids": self.made_for_kids,
            "contains_synthetic_media": self.contains_synthetic_media,
            "rights_reviewed": self.rights_reviewed,
            "ai_disclosure_reviewed": self.ai_disclosure_reviewed,
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else None,
            "captions_path": str(self.captions_path) if self.captions_path else None,
            "caption_language": self.caption_language,
            "caption_name": self.caption_name,
            "caption_upload": "automatic_after_video_insert" if self.captions_path else "not_configured",
            "playlist_id": self.playlist_id,
            "upload_blockers": self.upload_blockers,
        }

    def request_fingerprint(self) -> str:
        stat = self.video_path.stat()
        material = {
            "idempotency_key": self.idempotency_key,
            "video_path": str(self.video_path),
            "video_size": stat.st_size,
            "video_mtime_ns": stat.st_mtime_ns,
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else None,
            "thumbnail_size": self.thumbnail_path.stat().st_size if self.thumbnail_path else None,
            "thumbnail_mtime_ns": self.thumbnail_path.stat().st_mtime_ns if self.thumbnail_path else None,
            "resource": self.to_youtube_resource(),
            "notify_subscribers": self.notify_subscribers,
        }
        raw = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def load_manifest(
    manifest_path: str | Path,
    *,
    allowed_roots: Iterable[str | Path] | None = None,
) -> UploadManifest:
    path = Path(manifest_path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ManifestValidationError(f"Manifest is not a file: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestValidationError(f"Could not read valid JSON from manifest: {path}") from exc
    return UploadManifest.from_mapping(raw, base_dir=path.parent, allowed_roots=allowed_roots)
