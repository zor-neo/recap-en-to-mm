from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .manifest import ManifestValidationError, load_manifest
from .service import YouTubePublisher


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Separate, optional YouTube publishing layer for Recap outputs.")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="Validate and preview a manifest; never contacts YouTube.")
    validate.add_argument("manifest", help="Path to the JSON upload manifest.")
    upload = commands.add_parser("upload", help="Upload a reviewed manifest through YouTube Data API.")
    upload.add_argument("manifest", help="Path to the JSON upload manifest.")
    upload.add_argument("--confirm-upload", action="store_true", help="Explicitly authorize this one upload.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        if args.command == "validate":
            preview = manifest.preview()
            print(json.dumps({"status": "blocked" if preview["upload_blockers"] else "ready_for_review", "manifest": preview}, ensure_ascii=False, indent=2))
            return 2 if preview["upload_blockers"] else 0
        result = YouTubePublisher().upload_video(manifest, confirm_upload=args.confirm_upload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ManifestValidationError, PermissionError, FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"YouTube publisher: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"YouTube publisher failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
