from __future__ import annotations

import contextlib
import hashlib
import logging
import mimetypes
import os
import sys
from pathlib import Path
from typing import Any

from .ledger import UploadLedger, UploadLedgerError
from .manifest import UploadManifest, configured_allowed_roots, validate_media_path

logger = logging.getLogger("youtube_publisher")

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
EXTENDED_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"


def _enabled(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _validate_video_id(value: str) -> str:
    video_id = str(value).strip()
    if not video_id or len(video_id) > 128 or any(ch.isspace() for ch in video_id):
        raise ValueError("video_id is empty or malformed.")
    return video_id


class YouTubePublisher:
    """Optional YouTube Data API adapter. All network imports are lazy."""

    def __init__(self) -> None:
        self.package_dir = Path(__file__).resolve().parent
        configured_data = os.getenv("YOUTUBE_PUBLISHER_DATA_DIR", "").strip()
        self.data_dir = Path(configured_data).expanduser().resolve() if configured_data else self.package_dir
        secrets_value = os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "").strip()
        self.client_secrets_file = (
            Path(secrets_value).expanduser().resolve()
            if secrets_value
            else (self.package_dir / "secrets" / "client_secret.json").resolve()
        )
        ledger_value = os.getenv("YOUTUBE_UPLOAD_LEDGER", "").strip()
        self.ledger = UploadLedger(
            Path(ledger_value).expanduser() if ledger_value else self.data_dir / ".state" / "upload_ledger.json"
        )
        self._services: dict[bool, Any] = {}

    def _get_service(self, *, extended: bool = False) -> Any:
        if extended in self._services:
            return self._services[extended]
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError(
                "Optional YouTube dependencies are missing. Install youtube_publisher/requirements.txt."
            ) from exc

        if not self.client_secrets_file.is_file():
            raise FileNotFoundError(
                "Google OAuth client file not found. Set YOUTUBE_CLIENT_SECRETS_FILE or place "
                f"client_secret.json at {self.package_dir / 'secrets' / 'client_secret.json'}."
            )

        scopes = [UPLOAD_SCOPE]
        if extended:
            scopes.append(EXTENDED_SCOPE)
        token_path = self.data_dir / ".auth" / ("youtube_extended_token.json" if extended else "youtube_upload_token.json")
        token_path.parent.mkdir(parents=True, exist_ok=True)
        credentials = None
        if token_path.is_file():
            try:
                credentials = Credentials.from_authorized_user_file(str(token_path), scopes=scopes)
            except (ValueError, OSError):
                credentials = None

        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        if not credentials or not credentials.valid or not credentials.has_scopes(scopes):
            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secrets_file), scopes=scopes)
            # The Google OAuth library prints its login URL; stdio is reserved for MCP JSON-RPC.
            with contextlib.redirect_stdout(sys.stderr):
                credentials = flow.run_local_server(
                    host="localhost",
                    port=0,
                    open_browser=True,
                    authorization_prompt_message="Authorize YouTube access in your browser: {url}",
                    success_message="YouTube authorization complete. You may close this tab.",
                )
            token_path.write_text(credentials.to_json(), encoding="utf-8")
            try:
                os.chmod(token_path, 0o600)
            except OSError:
                pass

        service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        self._services[extended] = service
        return service

    @staticmethod
    def _check_upload_gates(manifest: UploadManifest, *, confirm_upload: bool) -> None:
        blockers = manifest.upload_blockers
        if blockers:
            raise PermissionError("Upload blocked by review checklist: " + " ".join(blockers))
        if not confirm_upload and not _enabled("YOUTUBE_AUTO_UPLOAD_ENABLED"):
            raise PermissionError(
                "No upload was made. Set confirm_upload=true after reviewing the draft, or explicitly enable "
                "YOUTUBE_AUTO_UPLOAD_ENABLED for a private/unlisted automation workflow."
            )
        if manifest.privacy_status == "public" and not _enabled("YOUTUBE_ALLOW_PUBLIC_UPLOADS"):
            raise PermissionError("Public uploads are disabled. Set YOUTUBE_ALLOW_PUBLIC_UPLOADS=true deliberately to enable them.")
        if manifest.publish_at and not _enabled("YOUTUBE_ALLOW_SCHEDULED_PUBLICATION"):
            raise PermissionError(
                "Scheduled public release is disabled. Set YOUTUBE_ALLOW_SCHEDULED_PUBLICATION=true after review."
            )

    @staticmethod
    def _caption_fingerprint(manifest: UploadManifest, caption_file: Path) -> str:
        digest = hashlib.sha256()
        digest.update(f"{manifest.caption_language or 'my'}\0{manifest.caption_name}\0".encode("utf-8"))
        with caption_file.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _find_existing_caption(youtube: Any, video_id: str, manifest: UploadManifest) -> dict[str, Any]:
        response = youtube.captions().list(part="snippet", videoId=video_id).execute()
        language = manifest.caption_language or "my"
        matches = []
        for track in response.get("items", []):
            snippet = track.get("snippet") or {}
            if (snippet.get("language") == language
                    and snippet.get("name") == manifest.caption_name):
                matches.append(track)
        published = [track for track in matches if (track.get("snippet") or {}).get("isDraft") is not True]
        if len(matches) == 1 and len(published) == 1:
            return {"match": matches[0], "ambiguous": False}
        return {"match": None, "ambiguous": bool(matches)}

    def _caption_stage_result(self, manifest: UploadManifest, video_id: str) -> dict[str, Any]:
        """Attach/reconcile only captions; never touches the already-uploaded video."""
        if not manifest.captions_path:
            return {"caption_status": "not_requested"}
        caption_file = validate_media_path(manifest.captions_path, kind="caption")
        caption_fingerprint = self._caption_fingerprint(manifest, caption_file)
        previous = self.ledger.get(manifest.idempotency_key) or {}
        stage = previous.get("caption_stage") if isinstance(previous.get("caption_stage"), dict) else {}
        saved_fingerprint = stage.get("fingerprint")
        if saved_fingerprint and saved_fingerprint != caption_fingerprint:
            return {
                "caption_status": "blocked",
                "caption_warning": "The SRT or caption settings changed after a prior caption attempt. The publisher will not replace or duplicate a track automatically; review it in YouTube Studio.",
            }
        if stage.get("status") == "complete":
            return {
                "caption_status": "already_uploaded",
                "caption_track_id": stage.get("caption_track_id"),
                "caption_language": manifest.caption_language,
                "caption_name": manifest.caption_name,
            }

        youtube = self._get_service(extended=True)
        try:
            found = self._find_existing_caption(youtube, video_id, manifest)
        except Exception as exc:
            self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                "status": "uncertain", "fingerprint": caption_fingerprint,
                "language": manifest.caption_language, "name": manifest.caption_name,
                "error_type": type(exc).__name__, "error": str(exc)[:1_000],
            })
            return {
                "caption_status": "uncertain",
                "caption_warning": f"Video is already uploaded; caption track check failed and no SRT insert was attempted: {type(exc).__name__}: {exc}",
            }
        if found["ambiguous"]:
            self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                "status": "blocked", "fingerprint": caption_fingerprint,
                "language": manifest.caption_language, "name": manifest.caption_name,
                "error": "Multiple matching caption tracks already exist.",
            })
            return {
                "caption_status": "blocked",
                "caption_warning": "Multiple matching Burmese caption tracks already exist. No duplicate was uploaded; review them in YouTube Studio.",
            }

        matched_track = found.get("match")
        if matched_track:
            track_id = matched_track.get("id")
            self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                "status": "complete", "fingerprint": caption_fingerprint,
                "language": manifest.caption_language, "name": manifest.caption_name,
                "caption_track_id": track_id, "reconciled": True,
            })
            return {
                "caption_status": "already_uploaded",
                "caption_track_id": track_id,
                "caption_language": manifest.caption_language,
                "caption_name": manifest.caption_name,
            }

        self.ledger.set_caption_stage(manifest.idempotency_key, stage={
            "status": "pending", "fingerprint": caption_fingerprint,
            "language": manifest.caption_language, "name": manifest.caption_name,
        })
        try:
            result = self.upload_caption_track(
                video_id, caption_file, language=str(manifest.caption_language or "my"),
                name=manifest.caption_name, is_draft=False,
            )
        except Exception as exc:
            # Reconcile an ambiguous response before allowing a caption-only retry.
            try:
                after_error = self._find_existing_caption(youtube, video_id, manifest)
            except Exception as check_exc:
                self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                    "status": "uncertain", "fingerprint": caption_fingerprint,
                    "language": manifest.caption_language, "name": manifest.caption_name,
                    "error_type": type(exc).__name__, "error": str(exc)[:1_000],
                    "reconcile_error": str(check_exc)[:1_000],
                })
                return {
                    "caption_status": "uncertain",
                    "caption_warning": f"Video is uploaded; caption insertion outcome is uncertain and the track list could not be checked: {type(exc).__name__}: {exc}",
                }
            if after_error.get("match") and not after_error.get("ambiguous"):
                track_id = after_error["match"].get("id")
                self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                    "status": "complete", "fingerprint": caption_fingerprint,
                    "language": manifest.caption_language, "name": manifest.caption_name,
                    "caption_track_id": track_id, "reconciled": True,
                })
                return {
                    "caption_status": "already_uploaded",
                    "caption_track_id": track_id,
                    "caption_language": manifest.caption_language,
                    "caption_name": manifest.caption_name,
                }
            if after_error.get("ambiguous"):
                status = "blocked"
                warning = "Video is uploaded; multiple matching caption tracks were found after an insert error. No further insert was attempted."
            else:
                status = "retryable"
                warning = f"Video is uploaded; the caption was not found after the insert error and can be retried without resending the video: {type(exc).__name__}: {exc}"
            self.ledger.set_caption_stage(manifest.idempotency_key, stage={
                "status": status, "fingerprint": caption_fingerprint,
                "language": manifest.caption_language, "name": manifest.caption_name,
                "error_type": type(exc).__name__, "error": str(exc)[:1_000],
            })
            return {"caption_status": status, "caption_warning": warning}

        self.ledger.set_caption_stage(manifest.idempotency_key, stage={
            "status": "complete", "fingerprint": caption_fingerprint,
            "language": manifest.caption_language, "name": manifest.caption_name,
            "caption_track_id": result.get("caption_track_id"),
        })
        return {
            "caption_status": "uploaded",
            "video_id": video_id,
            "caption_track_id": result.get("caption_track_id"),
            "caption_language": manifest.caption_language or "my",
            "caption_name": manifest.caption_name,
        }

    def _ensure_spoken_audio_language(self, manifest: UploadManifest, video_id: str) -> dict[str, Any]:
        """Set Burmese as the spoken-audio language, preserving the whole current snippet on update."""
        language = manifest.default_language or "my"
        try:
            youtube = self._get_service(extended=True)

            def read_snippet() -> dict[str, Any] | None:
                response = youtube.videos().list(part="snippet", id=video_id).execute()
                items = response.get("items") or []
                if not items:
                    return None
                return dict(items[0].get("snippet") or {})

            snippet = read_snippet()
            if snippet is None:
                return {
                    "spoken_audio_language_status": "retryable",
                    "spoken_audio_language": language,
                    "spoken_audio_language_warning": "Video uploaded, but YouTube returned no video snippet to set the spoken-audio language.",
                }
            if snippet.get("defaultAudioLanguage") == language:
                return {
                    "spoken_audio_language_status": "already_set",
                    "spoken_audio_language": language,
                }

            # videos.insert does not list defaultAudioLanguage as writable. For videos.update,
            # preserve every writable snippet field because snippet updates use replacement semantics.
            update_snippet: dict[str, Any] = {
                "title": snippet.get("title") or manifest.title,
                "description": snippet.get("description", manifest.description),
                "categoryId": snippet.get("categoryId") or manifest.category_id,
                "tags": list(snippet.get("tags") or []),
                "defaultLanguage": snippet.get("defaultLanguage") or manifest.default_language or "my",
                "defaultAudioLanguage": language,
            }
            try:
                updated = youtube.videos().update(
                    part="snippet", body={"id": video_id, "snippet": update_snippet},
                ).execute()
            except Exception as exc:
                # A lost response may still mean the update succeeded; read back before reporting retryable.
                try:
                    after_error = read_snippet()
                except Exception:
                    after_error = None
                if after_error and after_error.get("defaultAudioLanguage") == language:
                    return {
                        "spoken_audio_language_status": "already_set",
                        "spoken_audio_language": language,
                        "spoken_audio_language_reconciled": True,
                    }
                return {
                    "spoken_audio_language_status": "retryable",
                    "spoken_audio_language": language,
                    "spoken_audio_language_warning": f"Video uploaded, but spoken-audio language update failed: {type(exc).__name__}: {exc}",
                }

            returned_snippet = (updated or {}).get("snippet") or {}
            observed_language = returned_snippet.get("defaultAudioLanguage")
            if observed_language != language:
                verified = read_snippet()
                observed_language = verified.get("defaultAudioLanguage") if verified else None
            if observed_language == language:
                return {
                    "spoken_audio_language_status": "updated",
                    "spoken_audio_language": language,
                }
            return {
                "spoken_audio_language_status": "retryable",
                "spoken_audio_language": language,
                "spoken_audio_language_warning": "Video uploaded, but YouTube did not confirm the requested spoken-audio language; retry the same manifest to repair it.",
            }
        except Exception as exc:
            return {
                "spoken_audio_language_status": "retryable",
                "spoken_audio_language": language,
                "spoken_audio_language_warning": f"Video uploaded, but spoken-audio language could not be checked/set: {type(exc).__name__}: {exc}",
            }

    def upload_video(self, manifest: UploadManifest, *, confirm_upload: bool = False) -> dict[str, Any]:
        self._check_upload_gates(manifest, confirm_upload=confirm_upload)
        video_path = validate_media_path(manifest.video_path, kind="video")
        fingerprint = manifest.request_fingerprint()

        previous = self.ledger.get(manifest.idempotency_key)
        if previous:
            if previous.get("fingerprint") != fingerprint:
                raise UploadLedgerError(
                    "This idempotency_key was already used for different media or metadata. Use a new key."
                )
            if previous.get("status") == "complete":
                result = {**previous, "already_uploaded": True, "thumbnail_warning": None}
                video_id = str(previous["video_id"])
                result.update(self._ensure_spoken_audio_language(manifest, video_id))
                if manifest.captions_path:
                    # A completed video is never re-sent; only missing language/caption stages are repaired.
                    result.update(self._caption_stage_result(manifest, video_id))
                else:
                    result["caption_status"] = "not_requested"
                return result
            if previous.get("status") in {"pending", "uncertain"}:
                raise UploadLedgerError(
                    "An earlier upload is pending or uncertain. Check YouTube Studio/channel uploads and "
                    "reconcile the ledger before retrying."
                )

        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("Install the optional YouTube dependencies first.") from exc
        # Obtain the required snippet-update/caption scope before any video bytes are sent.
        youtube = self._get_service(extended=True)
        existing = self.ledger.reserve(manifest.idempotency_key, fingerprint)
        if existing:
            result = {**existing, "already_uploaded": True, "thumbnail_warning": None}
            video_id = str(existing["video_id"])
            result.update(self._ensure_spoken_audio_language(manifest, video_id))
            if manifest.captions_path:
                result.update(self._caption_stage_result(manifest, video_id))
            else:
                result["caption_status"] = "not_requested"
            return result

        request = youtube.videos().insert(
            part="snippet,status",
            body=manifest.to_youtube_resource(),
            media_body=MediaFileUpload(
                str(video_path),
                mimetype="video/mp4",
                chunksize=8 * 1024 * 1024,
                resumable=True,
            ),
            notifySubscribers=manifest.notify_subscribers,
        )
        response = None
        try:
            while response is None:
                status, response = request.next_chunk(num_retries=3)
                if status is not None:
                    logger.info("YouTube upload progress: %d%%", int(status.progress() * 100))
            video_id = str((response or {}).get("id", "")).strip()
            if not video_id:
                raise RuntimeError("YouTube returned a completed upload response without a video ID.")
        except BaseException as exc:
            # The server may have accepted the final chunk even if the client lost its response.
            # Block a blind retry until the user reconciles the channel against this job key.
            self.ledger.mark_uncertain(manifest.idempotency_key, fingerprint, exc)
            raise

        self.ledger.mark_complete(manifest.idempotency_key, fingerprint, video_id)
        result: dict[str, Any] = {
            "status": "uploaded",
            "video_id": video_id,
            "video_url": f"https://www.youtube.com/watch?v={video_id}",
            "privacy_status": manifest.privacy_status,
            "publish_at": manifest.publish_at,
            "already_uploaded": False,
            "thumbnail_set": False,
            "thumbnail_warning": None,
        }
        result.update(self._ensure_spoken_audio_language(manifest, video_id))
        if manifest.captions_path:
            result.update(self._caption_stage_result(manifest, video_id))
        else:
            result["caption_status"] = "not_requested"
        if manifest.thumbnail_path:
            try:
                self.set_custom_thumbnail(video_id, manifest.thumbnail_path)
                result["thumbnail_set"] = True
            except Exception as exc:  # Upload is already complete; report the independent thumbnail failure.
                result["thumbnail_warning"] = f"Video uploaded, but thumbnail setup failed: {type(exc).__name__}: {exc}"
        return result

    def set_custom_thumbnail(self, video_id: str, image_path: str | Path) -> dict[str, Any]:
        video_id = _validate_video_id(video_id)
        image = validate_media_path(image_path, kind="thumbnail")
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("Install the optional YouTube dependencies first.") from exc
        mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
        result = self._get_service(extended=False).thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(image), mimetype=mime, resumable=True),
        ).execute()
        return {"video_id": video_id, "thumbnail_set": True, "response_kind": result.get("kind", "youtube#thumbnailSet")}

    def upload_caption_track(
        self,
        video_id: str,
        captions_path: str | Path,
        *,
        language: str,
        name: str = "Burmese captions",
        is_draft: bool = False,
    ) -> dict[str, Any]:
        video_id = _validate_video_id(video_id)
        caption_file = validate_media_path(captions_path, kind="caption")
        language = language.strip()
        name = name.strip()
        if not language or len(language) > 35 or not name or len(name) > 150:
            raise ValueError("Caption language or track name is invalid.")
        try:
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise RuntimeError("Install the optional YouTube dependencies first.") from exc
        mime = mimetypes.guess_type(str(caption_file))[0] or "application/octet-stream"
        body = {
            "snippet": {
                "videoId": video_id,
                "language": language,
                "name": name,
                "isDraft": bool(is_draft),
            }
        }
        result = self._get_service(extended=True).captions().insert(
            part="snippet",
            body=body,
            media_body=MediaFileUpload(str(caption_file), mimetype=mime, resumable=True),
        ).execute()
        return {"video_id": video_id, "caption_track_id": result.get("id"), "language": language, "name": name}

    def add_to_playlist(self, video_id: str, playlist_id: str) -> dict[str, Any]:
        video_id = _validate_video_id(video_id)
        playlist_id = playlist_id.strip()
        if not playlist_id:
            raise ValueError("playlist_id cannot be empty.")
        body = {
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        }
        result = self._get_service(extended=True).playlistItems().insert(part="snippet", body=body).execute()
        return {"video_id": video_id, "playlist_id": playlist_id, "playlist_item_id": result.get("id")}

    def get_video_status(self, video_id: str) -> dict[str, Any]:
        video_id = _validate_video_id(video_id)
        response = self._get_service(extended=True).videos().list(
            part="processingDetails,status,snippet",
            id=video_id,
        ).execute()
        items = response.get("items", [])
        if not items:
            return {"video_id": video_id, "found": False}
        item = items[0]
        status = item.get("status", {})
        processing = item.get("processingDetails", {})
        snippet = item.get("snippet", {})
        return {
            "video_id": video_id,
            "found": True,
            "title": snippet.get("title"),
            "channel_id": snippet.get("channelId"),
            "privacy_status": status.get("privacyStatus"),
            "upload_status": status.get("uploadStatus"),
            "processing_status": processing.get("processingStatus"),
            "processing_progress": processing.get("processingProgress"),
            "failure_reason": processing.get("failureReason"),
        }

    def reconcile_upload(
        self,
        manifest: UploadManifest,
        *,
        video_id: str | None = None,
        confirmed_not_uploaded: bool = False,
    ) -> dict[str, Any]:
        return self.ledger.reconcile(
            manifest.idempotency_key,
            fingerprint=manifest.request_fingerprint(),
            video_id=_validate_video_id(video_id) if video_id else None,
            confirmed_not_uploaded=confirmed_not_uploaded,
        )
