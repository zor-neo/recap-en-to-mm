from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The controller launches this file by absolute path. Python adds app/ to
# sys.path, but sibling packages such as services/ live at the project root.
PROJECT_ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import EdgeSmartSync

PREFIX = "@@VRS_EVENT@@"


def emit(kind: str, **data) -> None:
    payload = {"kind": kind, **data}
    print(PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> int:
    if len(sys.argv) != 2:
        emit("error", message="render_worker requires one JSON config path")
        return 2
    cfg_path = Path(sys.argv[1]).resolve()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    stop_file = Path(cfg["stop_file"]).resolve()
    env_file = Path(str(cfg.get("gemini_env_path") or ""))
    if env_file.is_file():                      # only the proxy settings: Edge TTS needs no key
        try:
            import os
            from dotenv import dotenv_values
            for name, value in dotenv_values(env_file).items():
                if name in ("EDGE_TTS_PROXY", "GEMINI_PROXY") and value:
                    os.environ[name] = str(value)
        except Exception:
            pass

    def log(msg: str) -> None:
        emit("log", text=str(msg))

    def progress(current: int, total: int, label: str) -> None:
        emit("progress", current=int(current), total=int(total), label=str(label), stage="render")

    def request_tts_fallback(message: str, openrouter_available: bool) -> str:
        emit("tts_fallback_request", message=str(message), openrouter_available=bool(openrouter_available))
        raw = sys.stdin.readline()
        if not raw:
            return "cancel"
        try:
            choice = str(json.loads(raw).get("choice") or "cancel").strip().lower()
        except Exception:
            return "cancel"
        return choice if choice in {"openrouter", "edge_tts", "cancel"} else "cancel"

    try:
        runner = EdgeSmartSync(
            job_dir=cfg["job_dir"],
            source_path=cfg["source_path"],
            plan_path=cfg["plan_path"],
            voice=cfg["voice"],
            edge_tts_rate=cfg.get("edge_tts_rate", "+0%"),
            edge_tts_pitch=cfg.get("edge_tts_pitch", "+0Hz"),
            ffmpeg_path=cfg.get("ffmpeg_path"),
            ffprobe_path=cfg.get("ffprobe_path"),
            max_video_speed=float(cfg.get("max_video_speed", 1.5)),
            max_video_slow=float(cfg.get("max_video_slow", 1.35)),
            mirror_video=bool(cfg.get("mirror_video", True)),
            zoom_factor=float(cfg.get("zoom_factor", 1.05)),
            smooth_freeze_fallback=bool(cfg.get("smooth_freeze_fallback", False)),
            max_freeze_hold=float(cfg.get("max_freeze_hold", 0.75)),
            render_final_video=bool(cfg.get("render_final_video", True)),
            output_ratio=str(cfg.get("output_ratio", "16:9")),
            frame_fill=str(cfg.get("frame_fill", "blur")),
            background_gif=str(cfg.get("background_gif", "None")),
            video_quality=str(cfg.get("video_quality", "1080")),
            overlays=cfg.get("overlays") or {},
            log=log,
            progress=progress,
            should_stop=stop_file.exists,
            tts_fallback_prompt=request_tts_fallback,
        )
        runner.voice_volume_percent = int(cfg.get("voice_volume_percent", 100) or 100)
        runner.short_pauses = bool(cfg.get("short_pauses", False))
        runner.opening_video_path = str(cfg.get("opening_video_path") or "")
        runner.opening_audio_path = str(cfg.get("opening_audio_path") or "")
        runner.gemini_env_path = str(cfg.get("gemini_env_path") or "")        # Gemini TTS keys (the same .env)
        runner.gemini_direction = str(cfg.get("gemini_direction") or "")
        # Character introduction cards from TMDB synopsis/cast (optional)
        try:
            job_dir = Path(cfg["job_dir"])
            mc_path = job_dir / "movie_context.json"
            if mc_path.is_file():
                mc = json.loads(mc_path.read_text(encoding="utf-8"))
                plan = json.loads(Path(cfg["plan_path"]).read_text(encoding="utf-8"))
                segs = plan.get("tts_timing_segments") or plan.get("subtitle_segments") or []
                events = []
                cards_dir = job_dir / "character_cards"
                cards_dir.mkdir(parents=True, exist_ok=True)
                from character_card import make_character_card
                for char in (mc.get("characters") or []):
                    names = [char.get("name", "")] + (char.get("aliases") or []) + (char.get("trigger_words") or [])
                    names = [n for n in names if n]
                    first_time = None
                    for seg in segs:
                        text = str(seg.get("text", ""))
                        if any(n.lower() in text.lower() for n in names):
                            first_time = float(seg.get("audio_start", seg.get("start", 0.0)))
                            break
                    if first_time is None:
                        continue
                    safe = "".join(c if c.isalnum() else "_" for c in char.get("name", "char"))
                    card_path = cards_dir / f"{safe}.png"
                    if not card_path.is_file():
                        try:
                            make_character_card(Path(cfg["source_path"]), first_time, char.get("name", "Character"), char.get("name", "Character"), card_path)
                        except Exception as exc:
                            runner.log(f"Character card failed for {char.get('name')}: {exc}")
                            continue
                    if card_path.is_file():
                        events.append({"name": char.get("name", ""), "start": first_time, "duration": 2.0, "card_path": str(card_path)})
                runner.character_intro_events = events
                if events:
                    runner.log(f"Character intro cards: {len(events)}")
        except Exception as exc:
            runner.log(f"Character intro setup skipped: {exc}")
        runner.character_intro_events = getattr(runner, "character_intro_events", [])
        result = runner.run()
        emit("result", result=result)
        return 0
    except InterruptedError as exc:
        emit("stopped", message=str(exc))
        return 10
    except Exception as exc:
        emit("log", text=traceback.format_exc())
        emit("error", message=str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
