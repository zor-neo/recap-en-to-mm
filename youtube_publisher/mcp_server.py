from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

# The SDK's file runner may load this file outside package context. Ensure the
# repository root is importable, while keeping this layer isolated from app/.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from youtube_publisher.manifest import ManifestValidationError, UploadManifest, load_manifest  # noqa: E402
from youtube_publisher.service import YouTubePublisher  # noqa: E402

mcp = MCPServer("recap-youtube-publisher")
publisher = YouTubePublisher()

# MCP stdio reserves stdout for JSON-RPC. Emit only the service's percentage
# progress messages on stderr, where the Prepare client can relay them safely.
_progress_logger = logging.getLogger("youtube_publisher")
_progress_logger.setLevel(logging.INFO)
_progress_logger.propagate = False
if not any(getattr(handler, "_recap_progress_handler", False) for handler in _progress_logger.handlers):
    _progress_handler = logging.StreamHandler(sys.stderr)
    _progress_handler.setFormatter(logging.Formatter("%(message)s"))
    _progress_handler._recap_progress_handler = True  # type: ignore[attr-defined]
    _progress_logger.addHandler(_progress_handler)


def _load(path: str) -> UploadManifest:
    return load_manifest(path)


def _confirmed(confirm_action: bool, action: str) -> None:
    if not confirm_action:
        raise PermissionError(f"No action taken. Review the preview, then call again with confirm_action=true to {action}.")


@mcp.tool()
def preview_upload(manifest_path: str) -> dict[str, Any]:
    """Validate a local upload manifest and show exact metadata and blockers; makes no API call."""
    try:
        manifest = _load(manifest_path)
    except (OSError, ValueError, ManifestValidationError) as exc:
        return {"status": "invalid", "error": str(exc)}

    preview = manifest.preview()
    warnings: list[str] = []
    policy_blockers: list[str] = []
    previous = publisher.ledger.get(manifest.idempotency_key)
    if previous:
        if previous.get("fingerprint") != manifest.request_fingerprint():
            policy_blockers.append(
                "This idempotency key belongs to a different video or metadata payload; use the original reviewed draft or reconcile it."
            )
        elif previous.get("status") in {"pending", "uncertain"}:
            policy_blockers.append(
                "A prior video upload is pending or uncertain. Check YouTube Studio and reconcile before retrying."
            )
        elif previous.get("status") == "complete":
            preview["prior_upload"] = {
                "status": "complete",
                "video_id": previous.get("video_id"),
                "video_url": previous.get("video_url"),
                "caption_stage": previous.get("caption_stage"),
            }
            warnings.append(
                "This video is already uploaded. A confirmed retry will only reconcile or attach its caption track; it will not send the video again."
            )
    if manifest.privacy_status == "public" and os.getenv("YOUTUBE_ALLOW_PUBLIC_UPLOADS", "").lower() not in {"1", "true", "yes", "on"}:
        message = "Public upload is disabled by default; configure YOUTUBE_ALLOW_PUBLIC_UPLOADS only if intended."
        warnings.append(message)
        policy_blockers.append(message)
    if manifest.publish_at and os.getenv("YOUTUBE_ALLOW_SCHEDULED_PUBLICATION", "").lower() not in {"1", "true", "yes", "on"}:
        message = "Scheduled publication is disabled by default."
        warnings.append(message)
        policy_blockers.append(message)
    if not preview["upload_blockers"] and os.getenv("YOUTUBE_AUTO_UPLOAD_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        warnings.append("An explicit confirm_upload=true is required before the upload tool will send this video.")

    blocked = bool(preview["upload_blockers"] or policy_blockers)
    return {
        "status": "blocked" if blocked else "ready_for_review",
        "manifest": preview,
        "blockers": preview["upload_blockers"] + policy_blockers,
        "warnings": warnings,
        "network_used": False,
    }


@mcp.tool()
def upload_video(manifest_path: str, confirm_upload: bool = False) -> dict[str, Any]:
    """Upload a reviewed video, set its spoken-audio language, and attach its SRT; retries never resend a completed video."""
    manifest = _load(manifest_path)
    return publisher.upload_video(manifest, confirm_upload=confirm_upload)


@mcp.tool()
def get_video_status(video_id: str) -> dict[str, Any]:
    """Check YouTube processing and visibility; requires the optional extended OAuth scope."""
    return publisher.get_video_status(video_id)


@mcp.tool()
def set_custom_thumbnail(video_id: str, image_path: str, confirm_action: bool = False) -> dict[str, Any]:
    """Set a JPEG/PNG thumbnail from an allowed job-output folder after explicit confirmation."""
    _confirmed(confirm_action, "set this video's thumbnail")
    return publisher.set_custom_thumbnail(video_id, image_path)


@mcp.tool()
def upload_caption_track(
    video_id: str,
    captions_path: str,
    language: str,
    name: str = "Burmese captions",
    confirm_action: bool = False,
) -> dict[str, Any]:
    """Upload an SRT/VTT/etc. caption track after confirmation and with the extended OAuth scope."""
    _confirmed(confirm_action, "upload this caption track")
    return publisher.upload_caption_track(video_id, captions_path, language=language, name=name)


@mcp.tool()
def add_video_to_playlist(video_id: str, playlist_id: str, confirm_action: bool = False) -> dict[str, Any]:
    """Add a video to a specified playlist after confirmation; requires the extended OAuth scope."""
    _confirmed(confirm_action, "add this video to the selected playlist")
    return publisher.add_to_playlist(video_id, playlist_id)


@mcp.tool()
def reconcile_uncertain_upload(
    manifest_path: str,
    video_id: str = "",
    confirmed_not_uploaded: bool = False,
) -> dict[str, Any]:
    """Resolve an uncertain prior upload only after checking the authorized channel in YouTube Studio."""
    manifest = _load(manifest_path)
    if bool(video_id.strip()) == bool(confirmed_not_uploaded):
        raise ValueError("Provide an existing video_id OR set confirmed_not_uploaded=true, but not both.")
    return publisher.reconcile_upload(
        manifest,
        video_id=video_id.strip() or None,
        confirmed_not_uploaded=confirmed_not_uploaded,
    )


if __name__ == "__main__":
    mcp.run()
