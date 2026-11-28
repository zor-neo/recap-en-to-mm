from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable
from importlib import util as importlib_util

_ALLOWED_TOOLS = {
    "preview_upload", "upload_video", "set_custom_thumbnail", "get_video_status",
    "upload_caption_track", "add_video_to_playlist", "reconcile_uncertain_upload",
}
_LEGACY_PROTOCOL_VERSION = "2025-11-25"
_SUPPORTED_LEGACY_PROTOCOLS = {
    "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05",
}
_PUBLISHER_ENV_KEYS = {
    "YOUTUBE_ALLOW_PUBLIC_UPLOADS", "YOUTUBE_ALLOW_SCHEDULED_PUBLICATION", "YOUTUBE_ALLOWED_ROOTS",
    "YOUTUBE_AUTO_UPLOAD_ENABLED", "YOUTUBE_CLIENT_SECRETS_FILE", "YOUTUBE_PUBLISHER_DATA_DIR",
    "YOUTUBE_UPLOAD_LEDGER",
}
_SAFE_CHILD_ENVIRONMENT = {
    "PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "LOCALAPPDATA",
    "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "COMSPEC", "PATHEXT",
    "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ",
}


def _module_available(name: str) -> bool:
    try:
        return importlib_util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _mcp_v2_server_available() -> bool:
    try:
        from mcp.server import MCPServer  # noqa: F401
        return True
    except (ImportError, AttributeError):
        return False


def check_publisher_setup(
    repository_root: str | Path,
    environment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Check local publisher prerequisites without reading credentials or making network calls."""
    root = Path(repository_root).expanduser().resolve()
    env = {str(key): str(value) for key, value in (environment or {}).items() if str(key) in _PUBLISHER_ENV_KEYS}
    mcp_ready = _mcp_v2_server_available()
    google_modules = {
        "googleapiclient": _module_available("googleapiclient"),
        "google_auth_oauthlib": _module_available("google_auth_oauthlib"),
        "google.auth": _module_available("google.auth"),
    }
    configured_secret = env.get("YOUTUBE_CLIENT_SECRETS_FILE", "").strip()
    secret_path = Path(configured_secret).expanduser() if configured_secret else (
        root / "youtube_publisher" / "secrets" / "client_secret.json"
    )
    if not secret_path.is_absolute():
        secret_path = root / secret_path
    secret_path = secret_path.resolve(strict=False)
    configured_data = env.get("YOUTUBE_PUBLISHER_DATA_DIR", "").strip()
    data_dir = Path(configured_data).expanduser() if configured_data else root / "youtube_publisher"
    if not data_dir.is_absolute():
        data_dir = root / data_dir
    upload_token = data_dir.resolve(strict=False) / ".auth" / "youtube_upload_token.json"
    extended_token = data_dir.resolve(strict=False) / ".auth" / "youtube_extended_token.json"
    requirements = root / "youtube_publisher" / "requirements.txt"
    issues: list[str] = []
    if not mcp_ready:
        issues.append("The MCP SDK v2 server API is missing. Install youtube_publisher/requirements.txt into this app's Python environment.")
    missing_google = [name for name, available in google_modules.items() if not available]
    if missing_google:
        issues.append("YouTube API dependencies are missing: " + ", ".join(missing_google) + ".")
    if not secret_path.is_file():
        issues.append(f"Google Desktop OAuth client JSON was not found at: {secret_path}")
    return {
        "python_executable": sys.executable,
        "mcp_v2_server_ready": mcp_ready,
        "youtube_api_dependencies": google_modules,
        "oauth_client_file_exists": secret_path.is_file(),
        "oauth_client_path": str(secret_path),
        "upload_token_exists": upload_token.is_file(),
        "extended_token_exists": extended_token.is_file(),
        "ready_for_preview": mcp_ready,
        "ready_for_upload": mcp_ready and all(google_modules.values()) and secret_path.is_file(),
        "requirements_file": str(requirements),
        "install_command": f'"{sys.executable}" -m pip install -r "{requirements}"',
        "issues": issues,
        "network_used": False,
    }


def _decode_tool_result(result: Any) -> Any:
    if isinstance(result, dict):
        if result.get("isError"):
            messages = [str(item.get("text", "")) for item in result.get("content", []) if isinstance(item, dict)]
            raise RuntimeError("MCP publisher tool returned an error: " + "\n".join(item for item in messages if item))
        structured = result.get("structuredContent")
        if structured is not None:
            return structured
        content = result.get("content") or []
        texts = [str(item.get("text", "")) for item in content if isinstance(item, dict) and item.get("text")]
    else:
        if getattr(result, "isError", False):
            messages = [str(getattr(item, "text", "")) for item in getattr(result, "content", [])]
            raise RuntimeError("MCP publisher tool returned an error: " + "\n".join(item for item in messages if item))
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            return structured
        texts = [str(getattr(item, "text", "")) for item in (getattr(result, "content", None) or [])
                 if getattr(item, "text", None)]
    if not texts:
        return {"status": "ok", "content": []}
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return {"status": "ok", "text": joined}


def _read_lines(stream, destination: queue.Queue[str | None]) -> None:
    try:
        for line in stream:
            destination.put(line)
    finally:
        destination.put(None)


def _read_stderr(stream, tail: deque[str], progress_callback: Callable[[str], None] | None) -> None:
    if stream is None:
        return
    for line in stream:
        tail.append(line)
        if progress_callback is not None and re.search(r"YouTube upload progress:\s*\d+%", line, re.IGNORECASE):
            progress_callback(line.strip())


def _send(process: subprocess.Popen[str], payload: dict[str, Any]) -> None:
    if process.stdin is None:
        raise RuntimeError("MCP stdio input is unavailable.")
    process.stdin.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    process.stdin.flush()


def _receive_response(
    process: subprocess.Popen[str],
    stdout_lines: queue.Queue[str | None],
    request_id: int,
    *,
    timeout: float,
    stderr_tail: deque[str],
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for publisher MCP response id={request_id}.")
        try:
            line = stdout_lines.get(timeout=remaining)
        except queue.Empty as exc:
            raise TimeoutError(f"Timed out waiting for publisher MCP response id={request_id}.") from exc
        if line is None:
            detail = "".join(stderr_tail).strip()
            code = process.poll()
            raise RuntimeError(f"Publisher MCP server exited before responding (code {code}). {detail[-1800:]}")
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if message.get("id") != request_id:
            continue
        if isinstance(message.get("error"), dict):
            error = message["error"]
            raise RuntimeError(f"Publisher MCP protocol error {error.get('code')}: {error.get('message')}")
        result = message.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("Publisher MCP returned a malformed result object.")
        return result


def call_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    repository_root: str | Path,
    environment: dict[str, str] | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> Any:
    """Start the local publisher MCP server and call one explicitly allowlisted tool over stdio."""
    if tool_name not in _ALLOWED_TOOLS:
        raise ValueError(f"MCP tool is not enabled in the Prepare UI: {tool_name}")
    root = Path(repository_root).resolve()
    server = root / "youtube_publisher" / "mcp_server.py"
    if not server.is_file():
        raise FileNotFoundError(f"Publisher MCP server is missing: {server}")

    env = {key: value for key, value in os.environ.items() if key.upper() in _SAFE_CHILD_ENVIRONMENT}
    for key, value in (environment or {}).items():
        if str(key) in _PUBLISHER_ENV_KEYS:
            env[str(key)] = str(value)
    # Prepare always retains a distinct human confirmation gate.
    env["YOUTUBE_AUTO_UPLOAD_ENABLED"] = "false"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [sys.executable, "-u", str(server)],
        cwd=str(root), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=creationflags,
    )
    stdout_lines: queue.Queue[str | None] = queue.Queue()
    stderr_tail: deque[str] = deque(maxlen=80)
    stdout_thread = threading.Thread(target=_read_lines, args=(process.stdout, stdout_lines), daemon=True)

    stderr_thread = threading.Thread(
        target=_read_stderr, args=(process.stderr, stderr_tail, progress_callback), daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()
    timeout = 900.0 if tool_name == "upload_video" else 180.0
    try:
        _send(process, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": _LEGACY_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "recap-prepare", "version": "1.0.0"},
            },
        })
        initialized = _receive_response(process, stdout_lines, 1, timeout=20.0, stderr_tail=stderr_tail)
        protocol_version = initialized.get("protocolVersion", initialized.get("protocol_version"))
        if protocol_version not in _SUPPORTED_LEGACY_PROTOCOLS:
            raise RuntimeError(
                f"Publisher MCP negotiated unsupported legacy protocol {protocol_version!r}; "
                f"expected one of {sorted(_SUPPORTED_LEGACY_PROTOCOLS)}."
            )
        _send(process, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        _send(process, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        })
        result = _receive_response(process, stdout_lines, 2, timeout=timeout, stderr_tail=stderr_tail)
        return _decode_tool_result(result)
    finally:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3.0)
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
