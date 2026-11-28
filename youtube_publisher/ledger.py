from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class UploadLedgerError(RuntimeError):
    pass


class UploadLedger:
    """Small local ledger that blocks ambiguous retries and stores no OAuth secrets."""

    _lock = threading.RLock()

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve(strict=False)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "uploads": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise UploadLedgerError(f"Upload ledger is unreadable: {self.path}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("uploads"), dict):
            raise UploadLedgerError(f"Upload ledger has an invalid structure: {self.path}")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)

    def reserve(self, key: str, fingerprint: str) -> dict[str, Any] | None:
        """Return a completed prior record, or reserve the key for one upload."""
        with self._lock:
            data = self._read()
            records = data["uploads"]
            current = records.get(key)
            if current:
                if current.get("fingerprint") != fingerprint:
                    raise UploadLedgerError(
                        "This idempotency_key was already used for different media or metadata. Use a new key."
                    )
                status = current.get("status")
                if status == "complete":
                    return current
                if status in {"pending", "uncertain"}:
                    raise UploadLedgerError(
                        "An earlier upload with this idempotency_key is pending or uncertain. "
                        "Check the channel and reconcile it before retrying."
                    )
                if status != "retryable":
                    raise UploadLedgerError(f"Unexpected ledger status for this key: {status!r}")
            records[key] = {
                "status": "pending",
                "fingerprint": fingerprint,
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write(data)
            return None

    def mark_complete(self, key: str, fingerprint: str, video_id: str) -> None:
        with self._lock:
            data = self._read()
            data["uploads"][key] = {
                "status": "complete",
                "fingerprint": fingerprint,
                "video_id": video_id,
                "video_url": f"https://www.youtube.com/watch?v={video_id}",
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write(data)

    def mark_uncertain(self, key: str, fingerprint: str, error: BaseException) -> None:
        with self._lock:
            data = self._read()
            data["uploads"][key] = {
                "status": "uncertain",
                "fingerprint": fingerprint,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "error_type": type(error).__name__,
                "error": str(error)[:1_000],
            }
            self._write(data)

    def reconcile(
        self,
        key: str,
        *,
        fingerprint: str,
        video_id: str | None = None,
        confirmed_not_uploaded: bool = False,
    ) -> dict[str, Any]:
        """Resolve an uncertain upload only after checking YouTube Studio/channel uploads."""
        if bool(video_id) == bool(confirmed_not_uploaded):
            raise UploadLedgerError("Provide either video_id or confirmed_not_uploaded=true, but not both.")
        with self._lock:
            data = self._read()
            current = data["uploads"].get(key)
            if not current or current.get("fingerprint") != fingerprint:
                raise UploadLedgerError("No matching ledger entry exists for that key and fingerprint.")
            if current.get("status") not in {"pending", "uncertain"}:
                raise UploadLedgerError("Only pending or uncertain uploads can be reconciled.")
            if video_id:
                record = {
                    "status": "complete",
                    "fingerprint": fingerprint,
                    "video_id": video_id,
                    "video_url": f"https://www.youtube.com/watch?v={video_id}",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "reconciled": True,
                }
            else:
                record = {
                    "status": "retryable",
                    "fingerprint": fingerprint,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "reconciled": True,
                }
            data["uploads"][key] = record
            self._write(data)
            return record

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            return self._read()["uploads"].get(key)

    def set_caption_stage(self, key: str, *, stage: dict[str, Any]) -> dict[str, Any]:
        """Update caption delivery independently while preserving completed video identity."""
        allowed = {"pending", "uncertain", "retryable", "complete", "blocked"}
        if stage.get("status") not in allowed:
            raise UploadLedgerError(f"Unexpected caption stage status: {stage.get('status')!r}")
        with self._lock:
            data = self._read()
            current = data["uploads"].get(key)
            if not current or current.get("status") != "complete" or not current.get("video_id"):
                raise UploadLedgerError("Caption stage requires a completed video upload in the ledger.")
            previous = current.get("caption_stage")
            if isinstance(previous, dict) and previous.get("fingerprint") != stage.get("fingerprint"):
                raise UploadLedgerError("Caption payload changed after an earlier attempt; refusing to overwrite its ledger stage.")
            current["caption_stage"] = {
                **stage,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write(data)
            return current
