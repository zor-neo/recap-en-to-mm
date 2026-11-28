from __future__ import annotations

import gc
import hashlib
import importlib.util
import json
import math
import os
import re
import difflib
import shutil
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from bgm_planner import BGM_PLAN_VERSION, evaluate_bgm_cues, load_bgm_catalog
from opening_intro import OPENING_DURATION_SECONDS
from youtube_metadata import (
    GENERIC_FALLBACK_DESCRIPTION, GENERIC_FALLBACK_TITLE, is_generic_fallback_metadata,
    normalize_hashtags, validate_public_copy_excludes_official_titles,
)

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, str], None]
PLANNER_MODE = "timestamp_translation_en_to_mm_narrator_v1"
TRANSLATION_DIRECTION = "en_to_mm"   # an English video's direction; others are "<code>_to_mm" (2026-10-17)
TRANSLATION_PROMPT_VERSION = "burmese-narrator-v3-gender-neutral-greetings"
APPROVED_GENRE_GLOSSARY = """
Action — အက်ရှင်
Adventure — စွန့်စားခန်း
Comedy — ဟာသ
Drama — ဒရာမာ
Thriller — သည်းထိတ်ရင်ဖို
Suspense — ကျောချမ်းစရာသည်းထိပ်ရင်ဖိုဇာတ်ကား
Horror — ထိတ်လန့်သည်းဖိုဇာတ်ကား
Mystery — လျှို့ဝှက်ဆန်းကြယ်ဇာတ်လမ်း
Crime — မှုခင်းဇာတ်လမ်း
Detective — စုံထောက်ဇာတ်လမ်း
Romance — အချစ်ဇာတ်ကား
Romantic comedy — အချစ်ဟာသဇာတ်ကား
Science fiction (Sci-fi) — ခေတ်လွန်သိပ္ပံဇာတ်ကား
Fantasy — စိတ်ကူးယဉ်ဇာတ်လမ်း
Supernatural — သဘာဝလွန်ဇာတ်လမ်း
Psychological — လူ့အတွင်းစိတ်ကို လှစ်ဟပြတဲ့ဇာတ်ကား
War — စစ်ပွဲနောက်ခံဇာတ်လမ်း
Historical — သမိုင်းနောက်ခံဇာတ်ကား
Biographical — ဖြစ်ရပ်မှန်ဘဝဇာတ်လမ်း
Family — မိသားစုဒရာမာဇာတ်လမ်း
Coming-of-age — လူငယ်တစ်ယောက် အရွယ်ရောက်လာပုံကို ပြတဲ့ဇာတ်လမ်း
Survival — သက်စွန့်ဆံဖျားဇာတ်လမ်း
Disaster — သဘာဝဘေးအန္တရာယ်နောက်ခံဇာတ်ကား
Heist — လုယက်ဓားပြမှုဇာတ်ကြမ်းကား
Martial arts — သိုင်းဖိုက်တင်ဇာတ်ကား
Sports — အားကစားနောက်ခံဇာတ်လမ်း
Musical — သီချင်းဂီတအသားပေးဇာတ်ကား
Documentary — မှတ်တမ်းရုပ်ရှင်
Animation — ကာတွန်းဇာတ်ကား
Superhero — စူပါဟီးရိုးဇာတ်ကား
Western — ကောင်းဘွိုင်ဇာတ်ကား
""".strip()
# Whole-sentence lines like VOXCPM recap (2026-10-12): a line ends at a sentence end (or a clause after 6.5 s,
# a breath after 10 s, at most 24 s). The old 4-6 s lines cut 20-35% of sentences in two, and Gemini then told a
# sentence whole in its first line and said it again (or slid every next line one early). A job started with
# the old lines keeps them (its translation and voices stay).
SEGMENTATION_PROFILE = "v33_sentence_locked_6p5_10_24"
SHORT_SEGMENTATION_PROFILE = "v23_v2_local_sync_4p2_5p6"
SENTENCE_UNIT_TARGET = 6.5      # after this a clause mark (, ; :) may end the line
SENTENCE_UNIT_BREATH = 10.0     # after this a 0.35 s pause may end it
SENTENCE_UNIT_HARD = 24.0       # never longer
SENTENCE_UNIT_GAP = 1.5         # a pause this long always ends a line
# Original V2 visual boundary: first frame to last frame, every gap between two
# narration units split at its midpoint.
BOUNDARY_PROFILE = "v2_full_coverage_midpoint"
TITLE_PRESERVATION_VERSION = "original-movie-title-v1"
WHISPER_MODEL = "small.en"
WHISPER_LANGUAGE = "en"
# Any source language (2026-10-17, user: "don't fix Whisper to English"): an English video keeps small.en (and
# its old jobs keep their transcript and translation); any other language is heard by the multilingual medium
# model (WHISPER_MODEL_OTHER; config.json "whisper_model_other": "small" is faster on a PC without an NVIDIA
# GPU), and "Auto-detect" first asks the small multilingual base model which language the video speaks.
WHISPER_MODEL_OTHER = "medium"
WHISPER_DETECT_MODEL = "base"
SOURCE_LANGUAGES = {
    "en": "English", "zh": "Chinese", "hi": "Hindi", "ko": "Korean", "ja": "Japanese", "th": "Thai",
    "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay", "tl": "Filipino (Tagalog)", "es": "Spanish",
    "pt": "Portuguese", "fr": "French", "de": "German", "it": "Italian", "ru": "Russian", "tr": "Turkish",
    "ar": "Arabic", "bn": "Bengali", "ta": "Tamil", "te": "Telugu", "ur": "Urdu",
}


def source_language_name(code: str) -> str:
    return SOURCE_LANGUAGES.get(str(code or "").strip().lower(), str(code or "the source language"))


def whisper_choice(language: str, other_model: str = WHISPER_MODEL_OTHER) -> tuple[str, str]:
    """(Whisper model, language code) for a known source language."""
    code = str(language or "en").strip().lower()
    return (WHISPER_MODEL, WHISPER_LANGUAGE) if code == "en" else (str(other_model or WHISPER_MODEL_OTHER), code)


GEMINI_MODEL_FALLBACK_CHAIN = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.1-flash-lite",
]


GEMINI_BUSY_ROUNDS = 5                    # every model 503: wait and start the chain again this many times
GEMINI_BUSY_RETRY_FIRST_SECONDS = 300     # after a busy move, the first model is tried again this much later


class GeminiKeyPoolExhaustedError(RuntimeError):
    """Every configured Gemini model/key fallback was exhausted."""


def _is_gemini_key_rejection(exc: BaseException) -> bool:
    """Errors that should advance to the next key inside the SAME model."""
    import os
    if str(os.getenv('AI_PROVIDER') or 'gemini').lower() != 'gemini':
        return False
    text = str(exc).lower()
    return (
        "monthly spending cap" in text
        or "project-spend-caps" in text
        or "resource_exhausted" in text
        or "api_key_invalid" in text
        or "api key not valid" in text
        or "unauthenticated" in text
        or "permission_denied" in text
        or "permission denied" in text
        or bool(re.search(r"\b(?:401|403|429)\b", text))
    )


def _is_gemini_transient_model_error(exc: BaseException) -> bool:
    """Errors that should skip immediately to the NEXT model, restarting at key #1."""
    import os
    if str(os.getenv('AI_PROVIDER') or 'gemini').lower() != 'gemini':
        return False
    text = str(exc).lower()
    markers = (
        "503",
        "504",
        "unavailable",
        "service unavailable",
        "high demand",
        "overloaded",
        "deadline_exceeded",
        "deadline exceeded",
        "timeout",
        "timed out",
    )
    return any(marker in text for marker in markers)


def _gemini_key_pool_message(pool_size: int, model_count: int) -> str:
    return (
        f"Gemini fallback chain exhausted — {model_count} model(s) × up to {pool_size} key(s).\n\n"
        "429/quota/auth errors exhausted the configured key pool and no fallback model remains, "
        "or the final model returned a non-recoverable service error.\n"
        "ပြီးရင် START ကိုပြန်နှိပ်ပါ။ Gemini transcript နဲ့ ပြီးထားတဲ့ translation checkpoint ကို "
        "ပြန်သုံးပြီး ကျန်တဲ့ batch ကနေ ဆက်လုပ်ပါမယ်။"
    )


def _configure_gemini_key_pool(
    ai: Any,
    key_pool: list[tuple[str, str]],
    *,
    client_factory: Callable[..., Any],
    log: LogFn,
    request_timeout_seconds: int = 120,
    model_chain: list[str] | None = None,
) -> None:
    """Attach ordered model-major/key-minor Gemini fallback state.

    Policy:
      * 429/auth/quota -> next key in the current model.
      * After every key is rejected -> next model and restart from key #1.
      * 503/high-demand/timeout -> next model immediately and restart from key #1.
      * Model/key switches retry the exact same request without consuming validation retries.
    """
    if not key_pool:
        return

    models = [str(x).strip() for x in (model_chain or GEMINI_MODEL_FALLBACK_CHAIN) if str(x).strip()]
    if not models:
        models = [str(getattr(ai, "text_model", "gemini-3.5-flash") or "gemini-3.5-flash")]

    model_index = 0
    key_index = 0
    timeout_seconds = max(30, min(int(request_timeout_seconds), 600))
    http_options = {
        "timeout": timeout_seconds * 1000,
        "retryOptions": {"attempts": 1},
    }

    def build_client(key: str) -> Any:
        ai._enable_proxy()
        try:
            return client_factory(api_key=key, http_options=http_options)
        finally:
            ai._disable_proxy()

    def activate(mi: int, ki: int, *, reason: str | None = None) -> None:
        nonlocal model_index, key_index
        model_index = mi
        key_index = ki
        label, key = key_pool[key_index]
        model = models[model_index]
        ai.client = build_client(key)
        ai.text_model = model
        os.environ["GEMINI_API_KEY"] = key
        os.environ["GEMINI_TEXT_MODEL"] = model
        ai.api_key = key
        ai._recap_active_key_label = label
        ai._recap_active_model = model
        ai._recap_model_index = model_index
        ai._recap_key_index = key_index
        if reason:
            log(
                f"🔄 Gemini fallback ({reason}) → {model} | {label} "
                f"(model {model_index + 1}/{len(models)}, key {key_index + 1}/{len(key_pool)})"
            )

    # Replace the AIService client before the first planner request.
    activate(0, 0)

    def rotate_key() -> bool:
        next_key = key_index + 1
        if next_key >= len(key_pool):
            return False
        activate(model_index, next_key, reason="next key")
        return True

    def advance_model(reason: str = "next model") -> bool:
        next_model = model_index + 1
        if next_model >= len(models):
            return False
        # Required behavior: every model starts again at Key 1.
        activate(next_model, 0, reason=reason)
        return True

    def advance_after_key_pool() -> bool:
        busy["left_first_at"] = None      # a quota move is for good: no going back to the first model
        return advance_model("key pool exhausted")

    # 503 "high demand" (2026-10-17, users of the shared tool): one busy moment moved the job down the chain for
    # good, and a 503 on the last model stopped the whole job. Now every model busy -> wait (30 s, doubling, at
    # most 5 min) and start again from the first model, up to BUSY_ROUNDS times; and 5 minutes after a busy
    # move the next request tries the first model again.
    busy: dict[str, Any] = {"rounds": 0, "left_first_at": None, "first_key": 0}

    def advance_on_busy(reason: str = "503/high-demand/timeout") -> bool:
        if model_index == 0:
            busy["left_first_at"], busy["first_key"] = time.time(), key_index
        if advance_model(reason):
            return True
        busy["rounds"] += 1
        if busy["rounds"] > GEMINI_BUSY_ROUNDS:
            return False
        wait = min(300, 30 * 2 ** (busy["rounds"] - 1))
        log(f"⏳ Every Gemini model is busy (503) — waiting {wait} s, then trying again from {models[0]} "
            f"(round {busy['rounds']}/{GEMINI_BUSY_ROUNDS})")
        time.sleep(wait)
        activate(0, busy["first_key"], reason="busy models: start again")
        busy["left_first_at"] = None
        return True

    def back_to_first_model() -> None:
        left = busy["left_first_at"]
        if left is not None and model_index > 0 and time.time() - left >= GEMINI_BUSY_RETRY_FIRST_SECONDS:
            busy["left_first_at"] = None
            activate(0, busy["first_key"], reason=f"{models[0]} may be free again")

    ai._recap_back_to_first_model = back_to_first_model

    ai._recap_active_key_label = key_pool[0][0]
    ai._recap_active_model = models[0]
    ai._recap_key_pool_size = len(key_pool)
    ai._recap_model_pool_size = len(models)
    ai._recap_model_chain = list(models)
    ai._recap_rotate_gemini_key = rotate_key
    ai._recap_advance_gemini_model = advance_on_busy
    ai._recap_advance_after_key_pool = advance_after_key_pool
    log(f"🔑 Gemini key pool ready — {len(key_pool)} key(s); active: {key_pool[0][0]}")
    log("🤖 Gemini fallback chain: " + " → ".join(models))
    log(f"⏱️ Gemini request hard timeout: {timeout_seconds}s; planner retries remain enabled")


def _configure_gemini_key_pool_from_sdk(
    ai: Any,
    key_pool: list[tuple[str, str]],
    *,
    log: LogFn,
    request_timeout_seconds: int = 120,
    model_chain: list[str] | None = None,
) -> None:
    """Use the SDK's explicit Client export, not an incidental service-module attribute."""
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError("The google-genai package is required for Gemini translation.") from exc
    _configure_gemini_key_pool(
        ai,
        key_pool,
        client_factory=genai.Client,
        log=log,
        request_timeout_seconds=request_timeout_seconds,
        model_chain=model_chain,
    )


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Python module load မရပါ: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@contextmanager
def _pushd(path: Path):
    old = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def _probe_video_duration(ffprobe: str, source: Path) -> float:
    """Use the primary VIDEO stream as the source-of-truth duration.

    Some downloaded/trimmed MP4s contain a valid ~13 minute video stream but an
    accidentally long audio stream (for example ~44 minutes). format.duration then
    follows the long audio tail and would transcribe audio that has no video.
    Recap sync is visual, so v:0 duration is authoritative.
    """
    cmd = [
        ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(source),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode == 0:
        raw = (p.stdout or "").strip().splitlines()
        for line in raw:
            try:
                value = float(line.strip())
                if value > 0.05:
                    return value
            except Exception:
                pass

    # Fallback for unusual files where stream.duration is unavailable.
    p2 = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if p2.returncode != 0:
        raise RuntimeError("ffprobe duration failed:\n" + (p2.stderr or p.stderr)[-3000:])
    return float((p2.stdout or "0").strip())


def _probe_audio_duration(ffprobe: str, source: Path) -> float | None:
    p = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if p.returncode != 0:
        return None
    for line in (p.stdout or "").strip().splitlines():
        try:
            value = float(line.strip())
            if value > 0.0:
                return value
        except Exception:
            pass
    return None


# Real speech peaks far above this; -91 dB was observed on a video's muted end credits.


def _prepare_whisper_audio(ffmpeg: str, source: Path, job_dir: Path, video_duration: float, log: LogFn) -> Path:
    """Decode the video-length audio to a reusable 16 kHz mono WAV for local Whisper."""
    out = job_dir / "_whisper_audio_16k.wav"
    if out.is_file() and out.stat().st_size > 4096:
        log(f"♻️ Whisper trimmed audio reuse: {out.name}")
        return out
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source), "-map", "0:a:0", "-vn",
        "-t", f"{video_duration:.6f}",
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out),
    ]
    log(f"✂️ Preparing Whisper audio: trim to video duration {video_duration:.3f}s")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeError("Whisper audio preparation failed:\n" + (proc.stderr or "")[-3000:])
    return out


def _atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _source_fingerprint_for_mode(source: Path, planner_mode: str) -> str:
    st = source.stat()
    raw = json.dumps({
        "path": str(source.resolve()),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "planner_mode": planner_mode,
    }, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _fmt_ts(seconds: float) -> str:
    ms = max(0, int(round(float(seconds) * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _title_tokens(value: Any) -> list[str]:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    # Keep Latin and Myanmar runs distinct even when Burmese suffixes are attached with no space.
    return re.findall(r"[A-Za-z0-9]+|[\u1000-\u109F]+|[^\W_]+", normalized, flags=re.UNICODE)


def _contains_title(text: Any, title: Any) -> bool:
    title_tokens = _title_tokens(title)
    text_tokens = _title_tokens(text)
    if not title_tokens or not text_tokens:
        return False
    if len(title_tokens) == 1 and len(title_tokens[0]) < 4:
        return False
    width = len(title_tokens)
    return any(text_tokens[index:index + width] == title_tokens
               for index in range(len(text_tokens) - width + 1))


def _title_preservation_violations(items: list[dict[str, Any]], original_title: str) -> list[int]:
    """Return source IDs whose supplied movie title appears in source but not verbatim in output."""
    if not _title_tokens(original_title):
        return []
    return [int(item["id"]) for item in items
            if _contains_title(item.get("source_text"), original_title)
            and not _contains_title(item.get("translation"), original_title)]


def _translation_for_script_checks(item: dict[str, Any], original_title: str) -> str:
    """Exclude an intentionally preserved original-language title from Burmese-script checks."""
    text = str(item.get("translation") or "")
    if (_contains_title(item.get("source_text"), original_title)
            and _contains_title(text, original_title)):
        pattern = r"(?<![A-Za-z0-9])" + r"\s+".join(re.escape(part) for part in _clean(original_title).split()) + r"(?![A-Za-z0-9])"
        return re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return text


def _has_speakable_content(value: Any) -> bool:
    """Return True when text contains at least one Unicode letter/number.

    This rejects punctuation-only placeholders such as ``...`` or ``…`` before
    they can reach TTS. ``str.isalnum`` treats Burmese letters as content too.
    """
    text = _clean(value)
    return any(ch.isalnum() for ch in text)


def _sanitize_translation_text(value: Any) -> str:
    """Strip known Gemini audit/meta wrappers while preserving translated speech.

    V26 exposed a rare audit leak such as::

        [Unused filler adjustment skipped - translated faithfully: Reinvent the pyramid game.]

    The bracketed prefix is tool/audit metadata and must never be spoken by TTS.  When
    that exact wrapper appears, keep only the faithful translation inside it.
    """
    text = _clean(value)
    match = re.fullmatch(
        r"\[\s*Unused filler adjustment skipped\s*[-–—:]\s*translated faithfully\s*:\s*(.*?)\s*\]",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        inner = _clean(match.group(1))
        if inner:
            return inner
    return text


def _foreign_letters(text: Any) -> list[str]:
    """Letters that are neither Myanmar nor Latin outside ( ): Gemini sometimes writes Georgian
    letters inside a Burmese word (ဧည့်ခန်း came back as "მისခန်း"), which the voice cannot read."""
    bare = re.sub(r"\([^()]*\)", "", str(text or ""))
    return list(dict.fromkeys(
        ch for ch in bare
        if ch.isalpha() and not (0x1000 <= ord(ch) <= 0x109F or 0xA9E0 <= ord(ch) <= 0xA9FF
                                 or 0xAA60 <= ord(ch) <= 0xAA7F or ord(ch) <= 0x024F
                                 or 0x1E00 <= ord(ch) <= 0x1EFF)
    ))


def _drop_foreign_letters(
    items: list[dict[str, Any]], log: LogFn, original_title: str = "",
) -> list[dict[str, Any]]:
    """Last resort after the re-asks: drop the stray letters and name the line for review."""
    out = []
    for item in items:
        translation = str(item.get("translation") or "")
        title_match = None
        if (_contains_title(item.get("source_text"), original_title)
                and _contains_title(translation, original_title)):
            pattern = r"(?<![A-Za-z0-9])" + r"\s+".join(re.escape(part) for part in _clean(original_title).split()) + r"(?![A-Za-z0-9])"
            title_match = re.search(pattern, translation, flags=re.IGNORECASE)
        if title_match:
            outside = translation[:title_match.start()] + translation[title_match.end():]
        else:
            outside = translation
        letters = _foreign_letters(outside)
        if letters:
            if title_match:
                prefix = "".join(ch for ch in translation[:title_match.start()] if ch not in letters)
                suffix = "".join(ch for ch in translation[title_match.end():] if ch not in letters)
                text = re.sub(r"\s+", " ", prefix + title_match.group(0) + suffix).strip()
            else:
                text = _clean("".join(ch for ch in translation if ch not in letters))
            log(f"⚠️ ID {int(item['id']):05d}: removed letters of another script ({' '.join(letters)}); check this line")
            item = {**item, "translation": text}
        out.append(item)
    return out


# Burmese narration is read by a Burmese voice, so every word is in Burmese script (2026-10-12): English words
# left in the Burmese are read in an English accent, and a line mostly in English can come back from Edge TTS
# with no audio, which stopped the render.
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*[A-Za-z]")


def _latin_words(text: Any) -> list[str]:
    """English (Latin) words of 2+ letters outside ( ) in the Burmese narration."""
    bare = re.sub(r"\([^()]*\)", "", str(text or ""))
    return list(dict.fromkeys(_LATIN_WORD_RE.findall(bare)))


# A sentence split across two IDs was translated whole in the first one and then said again, or every ID after
# it said the NEXT ID's words (2026-10-12; 10-50 lines per video in the full tool). Each check re-asks the batch.
_NOTE_RE = re.compile(r"(?i)\b(?:context\s+carried|continu(?:ing|ed|es)\s+(?:from\s+)?id|carried\s+by\s+id|"
                      r"(?:previous|next|same)\s+id|id\s*\d{2,})\b")


def _note_text(text: Any) -> bool:
    """A translator's note (about IDs / context) instead of narration; also a line with no Burmese word outside ( )
    such as "(ရှေ့စာကြောင်း၏ အဆက်)" ("continuation of the previous sentence"), which the voice would read out."""
    value = str(text or "")
    bare = re.sub(r"\([^()]*\)", "", value)
    return bool(_NOTE_RE.search(value)) or not re.search(r"[\u1000-\u109F]", bare)


def _repeat_words(text: Any) -> list[str]:
    return [w for w in re.split(r"[\s၊။\"'“”‘’,.!?()\-–:]+", str(text or "")) if w]


def _repeated_tail_share(left: Any, right: Any) -> float:
    """How much of `right` the end of `left` already says (0-1). Spaced text (Burmese, English): by words,
    right needs 3+ words. Text with few spaces (Thai): by the longest shared run of letters, 10+ letters."""
    lw, rw = _repeat_words(left), _repeat_words(right)
    r_letters = re.sub(r"\s+", "", str(right or ""))
    if rw and len(r_letters) / len(rw) > 12:          # Thai-like: words are not split by spaces
        if len(r_letters) < 10:
            return 0.0
        tail = re.sub(r"\s+", "", str(left or ""))[-(len(r_letters) + 15):]
        match = difflib.SequenceMatcher(None, tail, r_letters, autojunk=False).find_longest_match(
            0, len(tail), 0, len(r_letters))
        return match.size / len(r_letters) if match.size >= 10 else 0.0
    if len(rw) < 3:
        return 0.0
    tail = set(lw[-(len(rw) + 3):])
    return sum(1 for w in rw if w in tail) / len(rw)


def find_repeated_next_lines(items: list[dict[str, Any]],
                             previous_context: list[dict[str, Any]] | None = None) -> list[tuple[int, int]]:
    """(left id, right id) where the end of the left translation already says the right one, although the
    sources do not repeat (a real repetition in the source is kept)."""
    sequence = list(previous_context[-1:] if previous_context else []) + list(items)
    found = []
    for left, right in zip(sequence, sequence[1:]):
        if (_repeated_tail_share(left.get("translation"), right.get("translation")) >= 0.6
                and _repeated_tail_share(left.get("source_text"), right.get("source_text")) < 0.5):
            found.append((int(left["id"]), int(right["id"])))
    return found


_DUP_STRIP_RE = re.compile(r"[\s၊။\"'“”‘’,.!?()\-–:—…]+")


def _char_grams(text: Any, n: int = 3) -> set[str]:
    value = _DUP_STRIP_RE.sub("", str(text or ""))
    return {value[i:i + n] for i in range(len(value) - n + 1)}


def find_near_duplicates(items: list[dict[str, Any]], previous_context: list[dict[str, Any]] | None = None, *,
                         span: int = 2, min_share: float = 0.6) -> list[tuple[int, int]]:
    """(a, b): lines at most `span` IDs apart whose translations say much the same while their sources do not."""
    prev = list(previous_context[-span:]) if previous_context else []
    seq = prev + list(items)
    found: list[tuple[int, int]] = []
    for i in range(len(seq)):
        ga = _char_grams(seq[i].get("translation"))
        if len(ga) < 12:
            continue
        for k in range(1, span + 1):
            j = i + k
            if j >= len(seq) or j < len(prev):
                continue
            gb = _char_grams(seq[j].get("translation"))
            if len(gb) < 12 or len(ga & gb) / min(len(ga), len(gb)) < min_share:
                continue
            sa, sb = _char_grams(seq[i].get("source_text")), _char_grams(seq[j].get("source_text"))
            if sa and sb and len(sa & sb) / min(len(sa), len(sb)) >= 0.5:
                continue
            found.append((int(seq[i]["id"]), int(seq[j]["id"])))
    return found


def _letter_count(text: Any) -> int:
    """Letters and digits, vowel signs left out: close to a syllable count in Burmese, Hindi and Thai alike
    (counting the signs too missed 2 of 8 slides read by hand)."""
    return max(1, sum(1 for ch in str(text or "") if unicodedata.category(ch)[0] in "LN"))


def _slid_runs(items: list[dict[str, Any]], next_source: Any = None, *, min_run: int = 4,
               min_items: int = 8) -> list[tuple[int, int]]:
    """(first ID, last ID) of runs whose translations carry the next ID's source line."""
    if len(items) < min_items:
        return []
    src = [_letter_count(x.get("source_text")) for x in items]
    src.append(_letter_count(next_source) if _clean(next_source) else 0)
    tr = [_letter_count(x.get("translation")) for x in items]
    ratios = sorted(t / s for t, s in zip(tr, src))
    ratio = ratios[len(ratios) // 2]
    own = [abs(math.log(t / (ratio * s))) for t, s in zip(tr, src)]
    nxt = [abs(math.log(t / (ratio * src[i + 1]))) if src[i + 1] else float("inf") for i, t in enumerate(tr)]
    runs: list[tuple[int, int]] = []
    i = 0
    while i < len(items):
        j = i
        while j < len(items) and nxt[j] < own[j]:
            j += 1
        if j - i >= min_run and sum(nxt[i:j]) < 0.45 * sum(own[i:j]) and sum(own[i:j]) / (j - i) > 0.3:
            runs.append((int(items[i]["id"]), int(items[j - 1]["id"])))
        i = max(j, i + 1)
    return runs


def _assert_speakable_translation_items(items: list[dict[str, Any]]) -> None:
    for item in items:
        source = _clean(item.get("source_text"))
        translation = _sanitize_translation_text(item.get("translation"))
        if _has_speakable_content(source) and not _has_speakable_content(translation):
            raise ValueError(
                f"Translation ID {item.get('id')} contains no speakable words "
                f"(got {translation!r}); placeholders/ellipsis are not allowed"
            )


def _pathological_repetition_segment_ids(transcript: dict[str, Any]) -> set[int]:
    """Detect unmistakable local-Whisper repetition hallucinations.

    This is deliberately conservative: only long raw ASR segments with extreme
    repetition are flagged.  It is mainly a safety net for cases such as a
    20-30 second segment made almost entirely of ``我...我...`` or ``冲冲冲...``.
    Ordinary stutters/repeated dialogue are not long or repetitive enough to trip it.
    """
    backend = str(transcript.get("backend") or "").lower()
    if "whisper" not in backend:
        return set()
    bad: set[int] = set()
    for index, seg in enumerate(transcript.get("segments") or []):
        if not isinstance(seg, dict):
            continue
        try:
            start = float(seg.get("start", 0.0) or 0.0)
            end = float(seg.get("end", start) or start)
        except Exception:
            continue
        duration = max(0.0, end - start)
        if duration < 4.0:
            continue
        text = _clean(seg.get("text"))
        chars = [ch.casefold() for ch in text if ch.isalnum()]
        if len(chars) < 24:
            continue
        counts: dict[str, int] = {}
        for ch in chars:
            counts[ch] = counts.get(ch, 0) + 1
        top_ratio = (max(counts.values()) / len(chars)) if counts else 0.0
        unique_ratio = (len(counts) / len(chars)) if chars else 1.0
        if top_ratio >= 0.72 and unique_ratio <= 0.18:
            try:
                sid = int(seg.get("id", index))
            except Exception:
                sid = index
            bad.add(sid)
    return bad


def _unit_is_low_information_repetition(unit: dict[str, Any]) -> bool:
    text = _clean(unit.get("source_text"))
    chars = [ch.casefold() for ch in text if ch.isalnum()]
    if not chars:
        return True
    if len(set(chars)) <= 1:
        return True
    tokens = []
    for token in text.split():
        cleaned = "".join(ch.casefold() for ch in token if ch.isalnum())
        if cleaned:
            tokens.append(cleaned)
    if len(tokens) >= 4:
        counts: dict[str, int] = {}
        for token in tokens:
            counts[token] = counts.get(token, 0) + 1
        top_ratio = max(counts.values()) / len(tokens)
        unique_ratio = len(counts) / len(tokens)
        if top_ratio >= 0.75 and unique_ratio <= 0.25:
            return True
    return False


# Whisper heard no real speech (2026-10-13, a user's second video): the English-only Whisper (small.en) does not
# stop on Hindi, Chinese, … speech - it writes a few English phrases again and again ("I'm not going to do it." ×40,
# "We are all" ×N) and most of the speech is lost. In real transcripts 0-0.1% of the lines repeat one of the 5
# before them; in those two videos 65% and 77% did. Since 2026-10-17 the source language is detected (or chosen),
# so this now means the wrong language was detected/chosen, or the video is mostly music or noise.
REPEAT_STOP_SHARE = 0.25
REPEAT_MIN_LINES = 10


def _repeated_line_share(transcript: dict[str, Any]) -> tuple[float, int, list[tuple[str, int]]]:
    """(share of lines (3+ words, or 6+ letters in a language written without spaces) that say the same as one of
    the 5 lines before them, lines counted, the most repeated lines with their counts)."""
    lines = []
    for seg in transcript.get("segments") or []:
        if isinstance(seg, dict):
            text = re.sub(r"[\W_]+", " ", _clean(seg.get("text")).lower()).strip()
            if len(text.split()) >= 3 or len(text.replace(" ", "")) >= 6:
                lines.append(text)
    if not lines:
        return 0.0, 0, []
    repeated = sum(1 for i, text in enumerate(lines) if text in lines[max(0, i - 5):i])
    counts: dict[str, int] = {}
    for text in lines:
        counts[text] = counts.get(text, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    return repeated / len(lines), len(lines), top


def _check_heard_speech(transcript: dict[str, Any], transcript_name: str, language_name: str = "English") -> None:
    """Stop before any Gemini request when Whisper clearly did not hear speech in the language it listened for."""
    share, count, top = _repeated_line_share(transcript)
    if count < REPEAT_MIN_LINES or share < REPEAT_STOP_SHARE:
        return
    examples = ", ".join(f'"{text}" ×{n}' for text, n in top if n > 1)
    raise RuntimeError(
        f"Whisper က {language_name} စကားကို ကောင်းကောင်း မကြားရပါဘူး — transcript ရဲ့ စာကြောင်း {share:.0%} က "
        f"တူတူ ထပ်နေပါတယ် ({examples})။\n"
        f"ဗီဒီယိုက {language_name} မဟုတ်ရင် Source language မှာ မှန်တဲ့ ဘာသာကို ရွေးပြီး (သို့) Auto-detect နဲ့ "
        "START ပြန်နှိပ်ပါ။\n"
        f"ဘာသာ မှန်ပါလျက် ဒီ error တက်ရင် {transcript_name} ကို ဖွင့်စစ်ပါ (သီချင်း / နောက်ခံဆူညံသံ များနေတာ ဖြစ်နိုင်ပါတယ်)။\n"
        f"Whisper ({language_name}) heard little real speech: {share:.0%} of its lines repeat ({examples}). "
        "If the video is in another language, choose it in Source language (or Auto-detect) and start again."
    )


def _filter_local_whisper_artifact_units(
    units: list[dict[str, Any]],
    transcript: dict[str, Any],
    *,
    log: LogFn | None = None,
) -> list[dict[str, Any]]:
    """Remove only atomic narration rows proven to come from ASR junk.

    IDs are intentionally NOT renumbered.  Keeping stable IDs lets an existing
    timestamp_translations.json reuse every unaffected translated row while obsolete
    hallucination rows are simply ignored.
    """
    pathological_ids = _pathological_repetition_segment_ids(transcript)
    kept: list[dict[str, Any]] = []
    dropped: list[tuple[int, str]] = []
    for unit in units:
        uid = int(unit.get("id", -1))
        source = _clean(unit.get("source_text"))
        if not _has_speakable_content(source):
            dropped.append((uid, "punctuation-only source"))
            continue
        source_ids = {int(value) for value in (unit.get("source_transcript_ids") or [unit.get("source_transcript_id", -1)])}
        if source_ids and source_ids.issubset(pathological_ids) and _unit_is_low_information_repetition(unit):
            dropped.append((uid, "Whisper repetition hallucination"))
            continue
        kept.append(unit)
    if dropped and log:
        preview = ", ".join(f"{uid:05d}" for uid, _reason in dropped[:12])
        suffix = "..." if len(dropped) > 12 else ""
        log(
            f"⚠️ Local Whisper artifact guard removed {len(dropped)} non-narration unit(s): "
            f"IDs {preview}{suffix}. Existing good translation cache remains reusable."
        )
        if pathological_ids:
            seg_preview = ", ".join(str(x) for x in sorted(pathological_ids)[:10])
            log(f"   ↳ pathological raw Whisper segment(s): {seg_preview}")
    return kept


def _plan_has_speakable_narration(plan: Any) -> bool:
    if not isinstance(plan, dict):
        return False
    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        return False
    return all(
        isinstance(seg, dict) and _has_speakable_content(seg.get("narration"))
        for seg in segments
    )


_COMMON_ABBREVIATIONS = {
    "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.",
    "vs.", "etc.", "e.g.", "i.e.",
}


def _word_ends_sentence(text: str) -> bool:
    cleaned = _clean(text).lower()
    if cleaned in _COMMON_ABBREVIATIONS:
        return False
    # ASR may split a person's name as "N." + "Ben".  Treat a
    # lone Latin initial as part of the following name instead of inventing a
    # standalone translation ID.
    if re.fullmatch(r"[a-z]\.['’\"”)]?", cleaned):
        return False
    return bool(re.search(r"[.!?…။।॥。！？۔؟][\"'’”)]?$", cleaned))


def _word_ends_soft_clause(text: str) -> bool:
    return bool(re.search(r"[;,:၊；，、،][\"'’”)]?$", _clean(text)))


def _fallback_word_tokens(text: str, start: float, end: float, transcript_id: int) -> list[dict[str, Any]]:
    words = re.findall(r"\S+", _clean(text))
    if not words or end <= start:
        return []
    step = (end - start) / len(words)
    return [
        {
            "text": word,
            "start": start + index * step,
            "end": start + (index + 1) * step,
            "source_transcript_id": transcript_id,
        }
        for index, word in enumerate(words)
    ]


def _transcript_word_tokens(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten timestamped transcript words while retaining measured times and source IDs."""
    tokens: list[dict[str, Any]] = []
    for raw_index, raw in enumerate(transcript.get("segments") or []):
        text = _clean(raw.get("text"))
        start = float(raw.get("start", 0.0) or 0.0)
        end = float(raw.get("end", start) or start)
        if not text or end <= start:
            continue
        transcript_id = int(raw.get("id", raw_index))
        measured: list[dict[str, Any]] = []
        for word in raw.get("words") or []:
            wt = _clean(word.get("text"))
            ws = float(word.get("start", start) or start)
            we = float(word.get("end", ws) or ws)
            if wt and we > ws:
                measured.append({
                    "text": wt,
                    "start": ws,
                    "end": we,
                    "source_transcript_id": transcript_id,
                })
        tokens.extend(measured or _fallback_word_tokens(text, start, end, transcript_id))
    tokens.sort(key=lambda item: (float(item["start"]), float(item["end"])))
    return tokens


def atomicize_timestamp_segments(
    transcript: dict[str, Any],
    *,
    max_duration: float = 5.6,
    target_duration: float = 4.2,
    max_words: int = 24,
    sentence_locked: bool = False,
    segment_breaks: bool = False,
) -> list[dict[str, Any]]:
    """Build V2-style local sync units from measured word timestamps.

    V23 deliberately keeps Smart Sync windows small.  The old sentence-locked planner could
    merge many raw ASR rows into 10-30 second units, so one short/long TTS result could make
    an entire scene feel late.  This profile still prefers real sentence/clause/pause
    boundaries, but it also applies a local ~4.2s target and ~5.6s hard cap.  Translation
    context is still supplied across IDs, so splitting a long sentence does not remove story
    context; it only gives Smart Sync more frequent timestamp anchors.
    """
    tokens = _transcript_word_tokens(transcript)
    units: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    target_duration = max(2.5, float(target_duration))
    max_duration = max(target_duration + 0.5, float(max_duration))
    min_natural_duration = min(1.8, target_duration * 0.4)
    # Whisper writes few sentence marks in some languages (2026-10-17: a Hindi video heard as Urdu had none, and
    # every line ran to 24 s). There, where Whisper ends one of its own segments - a pause - is a sentence end.
    segment_ends = {i for i, tok in enumerate(tokens)
                    if i + 1 == len(tokens) or tokens[i + 1]["source_transcript_id"] != tok["source_transcript_id"]}
    spoken = (float(tokens[-1]["end"]) - float(tokens[0]["start"])) if tokens else 0.0
    few_marks = sum(1 for tok in tokens if _word_ends_sentence(str(tok["text"]))) < spoken / 20.0

    def close_current(boundary: str) -> None:
        nonlocal current
        if not current:
            return
        source_ids = list(dict.fromkeys(int(word["source_transcript_id"]) for word in current))
        units.append({
            "source_transcript_id": source_ids[0],
            "source_transcript_ids": source_ids,
            "speech_start": round(float(current[0]["start"]), 3),
            "speech_end": round(float(current[-1]["end"]), 3),
            "source_text": _clean(" ".join(str(word["text"]) for word in current)),
            "semantic_boundary": boundary,
            "forced_boundary": boundary.startswith("forced"),
        })
        current = []

    for index, token in enumerate(tokens):
        current.append(token)
        duration = float(current[-1]["end"]) - float(current[0]["start"])
        text = str(token["text"])
        next_gap = 0.0
        if index + 1 < len(tokens):
            next_gap = max(0.0, float(tokens[index + 1]["start"]) - float(token["end"]))

        if sentence_locked:
            if next_gap >= SENTENCE_UNIT_GAP:
                close_current("pause")
            elif _word_ends_sentence(text) or (few_marks and index in segment_ends and duration >= 2.0):
                close_current("sentence")
            elif duration >= SENTENCE_UNIT_TARGET and _word_ends_soft_clause(text):
                close_current("clause")
            elif segment_breaks and index in segment_ends and duration >= SENTENCE_UNIT_BREATH:
                close_current("segment")       # not English: Whisper left out a mark, its segment ended (2026-10-17)
            elif duration >= SENTENCE_UNIT_BREATH and next_gap >= 0.35:
                close_current("pause")
            elif duration >= SENTENCE_UNIT_HARD:
                close_current("forced_long")
            continue
        # A real acoustic gap is always a safe boundary, even when the phrase is short.
        # This prevents a 20-50s silent/dialogue hole from being absorbed by the next unit.
        if next_gap >= 1.0:
            close_current("pause")
        elif _word_ends_sentence(text):
            close_current("sentence")
        elif _word_ends_soft_clause(text) and duration >= min_natural_duration:
            close_current("clause")
        elif duration >= min_natural_duration and next_gap >= 0.50:
            close_current("pause")
        elif duration >= target_duration and next_gap >= 0.16:
            close_current("pause")
        # V2-style local anchor: never allow a normal spoken unit to grow into a long
        # sentence-locked block merely because punctuation is missing.
        elif duration >= max_duration:
            close_current("forced_local")
    close_current("end_of_transcript")

    # A repeated name can also arrive as a measured 40–120 ms sentence of its
    # own (for example "Han." + "Han accidentally ...").  It is not useful as
    # narration and would create a false semantic ID, so fold only these tiny
    # one/two-token artifacts into the following complete unit.
    merged_units: list[dict[str, Any]] = []
    index = 0
    while index < len(units):
        unit = units[index]
        duration = float(unit["speech_end"]) - float(unit["speech_start"])
        token_count = len(re.findall(r"\S+", str(unit["source_text"])))
        following_gap = (
            float(units[index + 1]["speech_start"]) - float(unit["speech_end"])
            if index + 1 < len(units) else 9999.0
        )
        if duration <= 0.5 and token_count <= 2 and index + 1 < len(units) and following_gap <= 0.60:
            following = dict(units[index + 1])
            left_text = _clean(unit["source_text"])
            right_text = _clean(following["source_text"])
            left_word = _comparison_text(left_text.rstrip(".!?…。！？"))
            right_first = _comparison_text(right_text.split(maxsplit=1)[0] if right_text else "")
            combined_text = right_text if left_word and left_word == right_first else _clean(f"{left_text} {right_text}")
            following["speech_start"] = unit["speech_start"]
            following["source_text"] = combined_text
            following["source_transcript_ids"] = list(dict.fromkeys(
                list(unit["source_transcript_ids"]) + list(following["source_transcript_ids"])
            ))
            following["source_transcript_id"] = following["source_transcript_ids"][0]
            units[index + 1] = following
            index += 1
            continue
        merged_units.append(unit)
        index += 1
    units = merged_units

    for i, unit in enumerate(units, 1):
        unit["id"] = i
        unit["timestamp"] = f"{_fmt_ts(unit['speech_start'])} --> {_fmt_ts(unit['speech_end'])}"
    return units


def assign_full_coverage_boundaries(
    units: list[dict[str, Any]], video_duration: float, *, source_start_time: float = 0.0,
) -> list[dict[str, Any]]:
    """Give every atomic narration unit a contiguous visual interval.

    Source speech timestamps remain stored as speech_start/speech_end. Gaps between
    spoken units are split at the midpoint so the final rendered video retains full
    source coverage without merging narration IDs.
    """
    if not units:
        return []
    out = [dict(x) for x in units]
    source_start = max(0.0, min(float(video_duration), float(source_start_time)))
    out[0]["video_start"] = round(source_start, 3)
    for i in range(len(out) - 1):
        left = out[i]
        right = out[i + 1]
        le = float(left["speech_end"])
        rs = float(right["speech_start"])
        boundary = (le + rs) / 2.0 if rs >= le else max(le, rs)
        boundary = max(source_start, min(float(video_duration), boundary))
        left["video_end"] = round(boundary, 3)
        right["video_start"] = round(boundary, 3)
    out[-1]["video_end"] = round(float(video_duration), 3)
    for i, unit in enumerate(out):
        unit.setdefault("video_start", 0.0 if i == 0 else out[i - 1]["video_end"])
        unit.setdefault("video_end", round(float(unit["speech_end"]), 3))
    return out


def _batch_by_size(items: list[dict[str, Any]], *, max_items: int, max_chars: int) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    chars = 0
    for item in items:
        cost = len(str(item.get("source_text", ""))) + 96
        if current and (len(current) >= max_items or chars + cost > max_chars):
            batches.append(current)
            current = []
            chars = 0
        current.append(item)
        chars += cost
    if current:
        batches.append(current)
    return batches


def _source_lines(items: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"[ID {int(x['id']):05d}] [{x['timestamp']}] {_clean(x['source_text'])}"
        for x in items
    )


def _translation_lines(items: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"[ID {int(x['id']):05d}] [{x['timestamp']}] SOURCE: {_clean(x['source_text'])}\n"
        f"OUTPUT: {_clean(x.get('translation'))}"
        for x in items
    )


def _comparison_text(value: Any) -> str:
    return re.sub(r"[^\w\u1000-\u109f]+", "", _clean(value).lower(), flags=re.UNICODE)


def find_suspicious_adjacent_duplicates(
    items: list[dict[str, Any]],
    previous_context: list[dict[str, Any]] | None = None,
) -> list[tuple[int, int]]:
    """Find adjacent Burmese rows that repeat despite materially different sources."""
    sequence = list(previous_context[-1:] if previous_context else []) + list(items)
    suspicious: list[tuple[int, int]] = []
    for left, right in zip(sequence, sequence[1:]):
        left_tr = _comparison_text(left.get("translation"))
        right_tr = _comparison_text(right.get("translation"))
        if min(len(left_tr), len(right_tr)) < 12:
            continue
        translation_similarity = difflib.SequenceMatcher(None, left_tr, right_tr).ratio()
        if translation_similarity < 0.94:
            continue
        left_source = _comparison_text(left.get("source_text"))
        right_source = _comparison_text(right.get("source_text"))
        source_similarity = difflib.SequenceMatcher(None, left_source, right_source).ratio()
        if source_similarity < 0.86:
            suspicious.append((int(left["id"]), int(right["id"])))
    return suspicious


def _assert_no_adjacent_translation_duplicates(
    items: list[dict[str, Any]],
    previous_context: list[dict[str, Any]] | None = None,
) -> None:
    pairs = find_suspicious_adjacent_duplicates(items, previous_context)
    if pairs:
        labels = ", ".join(f"{left}/{right}" for left, right in pairs)
        raise ValueError(f"Suspicious adjacent duplicate Burmese translation IDs: {labels}")


def _extract_json_payload(raw_text: str) -> Any:
    raw = (raw_text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        for opener, closer in (("{", "}"), ("[", "]")):
            a, b = raw.find(opener), raw.rfind(closer)
            if a >= 0 and b > a:
                try:
                    return json.loads(raw[a:b + 1])
                except json.JSONDecodeError:
                    pass
        raise


def _gemini_json(ai: Any, prompt: str, *, retries: int = 3, log: LogFn | None = None) -> Any:
    """Run one logical Gemini request with model/key failover.

    Fallback switches never consume JSON/validation retries, so the exact same
    translation/cleanup/audit batch is resent after each switch.
    """
    last: Exception | None = None
    attempt = 1
    back = getattr(ai, "_recap_back_to_first_model", None)
    if callable(back):
        back()
    while attempt <= retries:
        try:
            ai._enable_proxy()
            try:
                response_text = ai.generate_content(prompt)
            finally:
                ai._disable_proxy()
            return _extract_json_payload(response_text)
        except Exception as exc:
            last = exc
            active_key = str(getattr(ai, "_recap_active_key_label", "GEMINI_API_KEY"))
            active_model = str(getattr(ai, "_recap_active_model", getattr(ai, "text_model", "Gemini")))

            if _is_gemini_key_rejection(exc):
                if log:
                    log(f"⚠️ {active_model} | {active_key} quota/auth rejection; trying next key...")
                rotate = getattr(ai, "_recap_rotate_gemini_key", None)
                if callable(rotate):
                    try:
                        if rotate():
                            continue  # exact same prompt; validation retry is untouched
                    except Exception as rotate_exc:
                        raise RuntimeError(f"Gemini key switch failed: {rotate_exc}") from rotate_exc

                # All keys in THIS model were rejected. Move to next model and Key 1.
                next_model = getattr(ai, "_recap_advance_after_key_pool", None)
                if callable(next_model):
                    try:
                        if next_model():
                            continue
                    except Exception as model_exc:
                        raise RuntimeError(f"Gemini model switch failed: {model_exc}") from model_exc

                switch = getattr(ai, "switch_to_openrouter", None)
                if callable(switch) and getattr(ai, "provider", "") == "gemini" and switch():
                    if log:
                        log("Gemini key pool exhausted; switching to OpenRouter fallback.")
                    ai._recap_active_key_label = "OPENROUTER_API_KEY"
                    ai._recap_active_model = ai.text_model
                    ai._recap_key_pool_size = 1
                    ai._recap_model_pool_size = 1
                    continue
                pool_size = int(getattr(ai, "_recap_key_pool_size", 1) or 1)
                model_count = int(getattr(ai, "_recap_model_pool_size", 1) or 1)
                if log:
                    log(f"⛔ Gemini fallback exhausted at {active_model}; no model/key remains.")
                raise GeminiKeyPoolExhaustedError(_gemini_key_pool_message(pool_size, model_count)) from exc

            if _is_gemini_transient_model_error(exc):
                # Required behavior: 503 / high-demand / timeout skips the rest of
                # the current model's keys and starts the next model from Key 1.
                if log:
                    log(f"⚠️ {active_model} service/timeout error; switching to next model from Key 1...")
                next_model = getattr(ai, "_recap_advance_gemini_model", None)
                if callable(next_model):
                    try:
                        if next_model("503/high-demand/timeout"):
                            continue  # exact same prompt; validation retry is untouched
                    except Exception as model_exc:
                        raise RuntimeError(f"Gemini model switch failed: {model_exc}") from model_exc
                if log:
                    log(f"⛔ Final Gemini model failed with service/timeout error: {exc}")
                raise RuntimeError(f"Gemini fallback chain exhausted after service/timeout error: {exc}") from exc

            if log:
                log(f"⚠️ Gemini JSON attempt {attempt}/{retries} failed: {exc}")
            if attempt < retries:
                time.sleep(1.2 * attempt)
            attempt += 1
    raise RuntimeError(f"Gemini JSON response failed after {retries} attempts: {last}")


def _load_runtime_config(runtime_root: Path) -> dict[str, Any]:
    path = runtime_root / "config" / "whisper.json"  # optional: whisper_backend / whisper_device / whisper_compute_type
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_story_context(
    ai: Any,
    units: list[dict[str, Any]],
    *,
    batch_max_items: int,
    log: LogFn,
    should_stop: Callable[[], bool],
    checkpoint_path: Path | None = None,
    source_fingerprint: str = "",
    reuse: bool = True,
) -> dict[str, Any]:
    """Create durable context memory in a separate pass before translation, resumably."""
    batches = _batch_by_size(units, max_items=batch_max_items, max_chars=24000)
    memory: dict[str, Any] = {
        "characters": [], "relationships": [], "places": [], "terms": [],
        "plot_state": [], "name_consistency": [], "unresolved": []
    }
    completed = 0
    if reuse and checkpoint_path and checkpoint_path.is_file():
        try:
            saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if saved.get("planner_mode") == PLANNER_MODE and saved.get("source_fingerprint") == source_fingerprint:
                completed = int(saved.get("completed_batches", 0) or 0)
                saved_memory = saved.get("context")
                if 0 <= completed <= len(batches) and isinstance(saved_memory, dict):
                    memory = saved_memory
                    if completed:
                        log(f"♻️ Story Context resume — {completed}/{len(batches)} batches already done")
                else:
                    completed = 0
        except Exception:
            completed = 0
    for i, batch in enumerate(batches, 1):
        if i <= completed:
            continue
        if should_stop():
            raise InterruptedError("STOP requested during story-context pass")
        prompt = f"""
You are building CONTEXT MEMORY for a later translation task.
Do not translate the transcript now. Do not write narration. Do not summarize away named facts.
Read this next chronological source chunk and UPDATE the existing compact context memory.
The memory exists only to keep names, relationships, terminology, locations, identities,
and the current story state consistent when later translation requests are sent in separate API calls.

RULES:
- Preserve exact character/place/object names as they appear in the source when known.
- Keep important relationships, aliases, roles, reveals, and terminology.
- Keep plot_state chronological but compact. Do not invent anything.
- If an earlier assumption is corrected by this chunk, update it.
- Return JSON only with these keys:
  characters, relationships, places, terms, plot_state, name_consistency, unresolved
- Each key must contain a compact JSON array. Keep the total memory concise enough to reuse in every later request.

EXISTING MEMORY:
{json.dumps(memory, ensure_ascii=False)}

SOURCE CHUNK {i}/{len(batches)}:
{_source_lines(batch)}
"""
        try:
            data = _gemini_json(ai, prompt, log=log)
            if not isinstance(data, dict):
                raise RuntimeError("Story context response must be a JSON object")
        except (GeminiKeyPoolExhaustedError, InterruptedError):
            raise
        except Exception as exc:
            # 2026-10-12, a user's run: "Gemini JSON response failed after 3 attempts: Expecting ':' delimiter"
            # stopped the whole job here (Resume then worked). The memory only helps keep names consistent,
            # so one unreadable chunk is left out and the job goes on.
            log(f"⚠️ Story Context {i}/{len(batches)}: Gemini's answer could not be read ({str(exc)[:160]}); "
                "this part is left out of the story memory")
            data = memory
        memory = {
            "characters": list(data.get("characters") or []),
            "relationships": list(data.get("relationships") or []),
            "places": list(data.get("places") or []),
            "terms": list(data.get("terms") or []),
            "plot_state": list(data.get("plot_state") or []),
            "name_consistency": list(data.get("name_consistency") or []),
            "unresolved": list(data.get("unresolved") or []),
        }
        if checkpoint_path:
            _atomic_json(checkpoint_path, {
                "planner_mode": PLANNER_MODE,
                "source_fingerprint": source_fingerprint,
                "completed_batches": i,
                "total_batches": len(batches),
                "context": memory,
            })
        log(f"🧠 Story Context {i}/{len(batches)} updated")
    return memory


PUBLICATION_METADATA_VERSION = 12
PUBLICATION_METADATA_PROMPT_VERSION = "gmr-opening-film-intro-burmese-greeting-v12"
PUBLICATION_TITLE_SUFFIX = " (Retold by GMR)"


_GENRE_SOURCE_MAP = (
    ("romantic comedy", r"\bromantic[\s-]+comedy\b", "အချစ်ဟာသဇာတ်ကား", True),
    ("science fiction", r"\b(?:science[\s-]+fiction|sci[\s-]*fi)\b", "ခေတ်လွန်သိပ္ပံဇာတ်ကား", True),
    ("martial arts", r"\bmartial[\s-]+arts?\b", "သိုင်းဖိုက်တင်ဇာတ်ကား", False),
    ("coming-of-age", r"\bcoming[\s-]+of[\s-]+age\b", "လူငယ်တစ်ယောက် အရွယ်ရောက်လာပုံကို ပြတဲ့ဇာတ်လမ်း", False),
    ("action", r"\baction\b", "အက်ရှင်", True),
    ("adventure", r"\badventure\b", "စွန့်စားခန်း", True),
    ("comedy", r"\bcomedy\b", "ဟာသ", True),
    ("drama", r"\bdrama\b", "ဒရာမာ", True),
    ("thriller", r"\bthriller\b", "သည်းထိတ်ရင်ဖို", False),
    ("suspense", r"\bsuspense\b", "ကျောချမ်းစရာသည်းထိပ်ရင်ဖိုဇာတ်ကား", False),
    ("horror", r"\bhorror\b", "ထိတ်လန့်သည်းဖိုဇာတ်ကား", True),
    ("mystery", r"\bmystery\b", "လျှို့ဝှက်ဆန်းကြယ်ဇာတ်လမ်း", True),
    ("crime", r"\bcrime\b", "မှုခင်းဇာတ်လမ်း", True),
    ("detective", r"\bdetective\b", "စုံထောက်ဇာတ်လမ်း", True),
    ("romance", r"\bromance\b", "အချစ်ဇာတ်ကား", True),
    ("fantasy", r"\bfantasy\b", "စိတ်ကူးယဉ်ဇာတ်လမ်း", False),
    ("supernatural", r"\bsupernatural\b", "သဘာဝလွန်ဇာတ်လမ်း", False),
    ("psychological", r"\bpsychological\b", "လူ့အတွင်းစိတ်ကို လှစ်ဟပြတဲ့ဇာတ်ကား", False),
    ("war", r"\bwar\b", "စစ်ပွဲနောက်ခံဇာတ်လမ်း", True),
    ("historical", r"\bhistorical\b", "သမိုင်းနောက်ခံဇာတ်ကား", True),
    ("biographical", r"\bbiographical\b", "ဖြစ်ရပ်မှန်ဘဝဇာတ်လမ်း", True),
    ("family", r"\bfamily\b", "မိသားစုဒရာမာဇာတ်လမ်း", True),
    ("survival", r"\bsurvival\b", "သက်စွန့်ဆံဖျားဇာတ်လမ်း", False),
    ("disaster", r"\bdisaster\b", "သဘာဝဘေးအန္တရာယ်နောက်ခံဇာတ်ကား", False),
    ("heist", r"\bheist\b", "လုယက်ဓားပြမှုဇာတ်ကြမ်းကား", False),
    ("sports", r"\bsports?\b", "အားကစားနောက်ခံဇာတ်လမ်း", True),
    ("musical", r"\bmusical\b", "သီချင်းဂီတအသားပေးဇာတ်ကား", False),
    ("documentary", r"\bdocumentary\b", "မှတ်တမ်းရုပ်ရှင်", False),
    ("animation", r"\banimation\b", "ကာတွန်းဇာတ်ကား", True),
    ("superhero", r"\bsuperhero\b", "စူပါဟီးရိုးဇာတ်ကား", False),
    ("western", r"\bwestern\b", "ကောင်းဘွိုင်ဇာတ်ကား", True),
)


def _source_genre_requirements(source_text: str, original_title: str = "") -> list[tuple[str, str]]:
    source = str(source_text or "")
    if original_title:
        source = re.sub(re.escape(_clean(original_title)), " ", source, flags=re.IGNORECASE)
    lowered = source.casefold()
    has_film_context = bool(re.search(r"\b(?:film|movie|motion picture|series|genre|cinema)\b", lowered))
    found: list[tuple[str, str]] = []
    for name, pattern, burmese, require_context in _GENRE_SOURCE_MAP:
        if require_context and not has_film_context:
            continue
        if re.search(pattern, lowered):
            found.append((name, burmese))
    if re.search(r"\bromantic[\s-]+comedy\b", lowered):
        found = [(name, burmese) for name, burmese in found if name != "comedy"]
    return found


def _normalize_approved_genre_translation(source_text: str, translation: str, original_title: str = "") -> str:
    """Repair the documented prior Burmese phonetic spelling of thriller in cached edits."""
    result = str(translation or "")
    required = dict(_source_genre_requirements(source_text, original_title))
    if "thriller" in required and required["thriller"] not in result:
        result = result.replace("သရိုင်လာ", required["thriller"])
    return result


def _genre_translation_violations(
    current: list[dict[str, Any]], translated: list[dict[str, Any]], original_title: str = "",
) -> list[str]:
    source_by_id = {int(row["id"]): str(row.get("source_text") or "") for row in current}
    issues: list[str] = []
    for row in translated:
        uid = int(row["id"])
        text = _normalize_approved_genre_translation(
            source_by_id.get(uid, ""), str(row.get("translation") or ""), original_title,
        )
        for source_term, burmese_term in _source_genre_requirements(source_by_id.get(uid, ""), original_title):
            if burmese_term not in text:
                issues.append(f"ID {uid:05d} {source_term!r} → {burmese_term}")
    return issues


def _metadata_source_sample(units: list[dict[str, Any]], limit: int = 140) -> list[dict[str, Any]]:
    if len(units) <= limit:
        return units
    indexes = {round(i * (len(units) - 1) / (limit - 1)) for i in range(limit)}
    return [units[i] for i in sorted(indexes)]


def _timestamp_units_fingerprint(units: list[dict[str, Any]]) -> str:
    payload = [{
        "id": row.get("id"),
        "speech_start": row.get("speech_start"),
        "speech_end": row.get("speech_end"),
        "source_text": _clean(row.get("source_text")),
    } for row in units]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


OPENING_CHAPTER_TITLE = "The Beginning"
CHAPTER_FILL_TITLES = [
    OPENING_CHAPTER_TITLE, "The First Shadow", "Into the Unknown", "Hidden Currents",
    "Fading Echoes", "Unseen Threads", "The Final Turn", "Beyond the Silence",
]
CHAPTER_REPAIR_TITLES = [
    "A Hidden Motive", "Rising Danger", "Unexpected Ally", "Point of No Return",
    "The Final Choice", "A New Threat", "Hidden Betrayal", "Last Chance", "Final Reckoning",
]


def _enforce_unique_chapter_titles(chapters: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Give the 00:00 chapter an explicit beginning title and repair repeated labels."""
    result = [dict(row) for row in chapters]
    if result:
        result[0]["title"] = OPENING_CHAPTER_TITLE
    used: set[str] = set()
    changed = False
    for index, row in enumerate(result):
        title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip()
        folded = title.casefold()
        if index > 0 and (not title or folded in used):
            replacement = next((candidate for candidate in CHAPTER_REPAIR_TITLES
                                if candidate.casefold() not in used), None)
            if replacement is None:
                replacement = f"Turning Point {index + 1}"
            title = replacement
            folded = title.casefold()
            changed = True
        if index == 0 and title != str(chapters[0].get("title") or "").strip():
            changed = True
        row["title"] = title
        used.add(folded)
    return result, changed


def _target_chapter_count(duration: float) -> int:
    seconds = max(0.0, float(duration or 0.0))
    if seconds >= 120.0:
        return max(6, min(8, int((seconds + 119.0) // 120.0)))
    return max(3, min(5, int(seconds // 30.0) + 1))


def _ensure_chapter_density(
    chapters: list[dict[str, Any]], units: list[dict[str, Any]], target: int,
) -> list[dict[str, Any]]:
    """Fill underspecified chapter plans by splitting their widest valid source-time gaps."""
    if not units:
        return []
    ordered: list[tuple[int, int, float]] = []
    seen_ids: set[int] = set()
    for index, row in enumerate(units):
        try:
            uid = int(row["id"])
            start = float(row.get("speech_start", row.get("start", index * 12.0)))
        except (KeyError, TypeError, ValueError):
            continue
        if uid not in seen_ids:
            ordered.append((index, uid, start))
            seen_ids.add(uid)
    if not ordered:
        return []
    target = max(1, min(8, int(target), len(ordered)))
    order_by_id = {uid: (index, start) for index, uid, start in ordered}
    result: list[dict[str, Any]] = []
    chapter_ids: set[int] = set()
    for row in chapters:
        try:
            uid = int(row["start_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if uid not in order_by_id or uid in chapter_ids:
            continue
        chapter_ids.add(uid)
        result.append({"start_id": uid, "title": str(row.get("title") or "").strip()})
    result.sort(key=lambda row: order_by_id[int(row["start_id"])][0])
    first_id = ordered[0][1]
    if not result or int(result[0]["start_id"]) != first_id:
        result.insert(0, {"start_id": first_id, "title": CHAPTER_FILL_TITLES[0]})

    while len(result) < target:
        gaps: list[tuple[float, float, int, int, int, float]] = []
        for chapter_index, left in enumerate(result):
            left_index, left_time = order_by_id[int(left["start_id"])]
            has_right_chapter = chapter_index + 1 < len(result)
            if has_right_chapter:
                right = result[chapter_index + 1]
                right_index, right_time = order_by_id[int(right["start_id"])]
            else:
                right_index, right_time = ordered[-1][0], ordered[-1][2]
            candidates = [
                (unit_index, uid, start)
                for unit_index, uid, start in ordered
                if unit_index > left_index and unit_index < right_index and uid not in chapter_ids
                and start - left_time >= 10.0 and right_time - start >= 10.0
            ]
            if candidates:
                midpoint = (left_time + right_time) / 2.0
                chosen = min(candidates, key=lambda row: (abs(row[2] - midpoint), row[0]))
                gaps.append((right_time - left_time, midpoint, left_index, right_index, chosen[1], chosen[2]))
        if not gaps:
            break
        _width, _midpoint, _left_index, _right_index, uid, _start = max(gaps, key=lambda row: row[0])
        used_titles = {str(row.get("title") or "").casefold() for row in result}
        title = next((item for item in CHAPTER_FILL_TITLES if item.casefold() not in used_titles), "Beyond the Silence")
        result.append({"start_id": uid, "title": title})
        chapter_ids.add(uid)
        result.sort(key=lambda row: order_by_id[int(row["start_id"])][0])
    return result[:8]


def _fallback_publication_metadata(source_title: str, story_units: list[dict[str, Any]], duration: float) -> dict[str, Any]:
    title = GENERIC_FALLBACK_TITLE
    description = GENERIC_FALLBACK_DESCRIPTION
    target_chapters = _target_chapter_count(duration)
    n = min(target_chapters, len(story_units))
    if len(story_units) >= n:
        indexes = sorted({round(i * (len(story_units) - 1) / max(1, n - 1)) for i in range(n)})
    else:
        indexes = list(range(len(story_units)))
    chapters = [{"start_id": int(story_units[index]["id"]), "title": CHAPTER_FILL_TITLES[i % len(CHAPTER_FILL_TITLES)]}
                for i, index in enumerate(indexes)]
    chapters = _ensure_chapter_density(chapters, story_units, target_chapters)
    chapters, _repaired = _enforce_unique_chapter_titles(chapters)
    return {"title": title, "description_body": description,
            "thumbnail_hook": "ဖုံးကွယ်ထားတဲ့ အမှန်တရား",
            "hashtags": ["#မြန်မာဇာတ်လမ်း", "#ရုပ်ရှင်ဇာတ်လမ်း", "#GMR"],
            "tags": ["ရုပ်ရှင်ဇာတ်လမ်း", "မြန်မာဇာတ်ကြောင်း", "movie recap", "film recap", "GMR"],
            "excluded_movie_titles": [],
            "category_id": "1", "chapters": chapters,
            "default_language": "my", "localizations": {},
            "opening_analysis": {"kind": "unknown", "cut_through_id": None, "confidence": 0.0,
                                 "reason": "AI metadata request unavailable; safe prepend used."},
            "opening_edit": {"remove_source_ids": [], "movie_intro_ids": [],
                             "story_start_id": int(story_units[0]["id"]) if story_units else None,
                             "confidence": 0.0, "reason": "AI unavailable; preserve all source speech."},
            "generation_status": "fallback_review_required"}


def _cached_metadata_quality_issue(metadata: dict[str, Any]) -> str | None:
    if metadata.get("generation_status") != "ai_generated":
        return "cached draft was marked for fallback review"
    if is_generic_fallback_metadata(metadata):
        return "cached copy matches the generic fallback"
    title = str(metadata.get("title") or "").strip()
    description = str(metadata.get("description_body") or "").strip()
    if not title or not description or not re.search(r"[\u1000-\u109F]", title + description):
        return "cached Burmese title or description is missing"
    if len(title) > 80 or len(description.encode("utf-8")) > 3500:
        return "cached public copy exceeds safe draft limits"
    chapters = metadata.get("chapters")
    if not isinstance(chapters, list) or len(chapters) < 3:
        return "cached draft has too few chapters"
    if len(chapters) > 8:
        return "cached draft has more than eight chapters"
    titles = [re.sub(r"\s+", " ", str(row.get("title") or "")).strip().casefold()
              for row in chapters if isinstance(row, dict)]
    if len(titles) != len(chapters) or any(not title for title in titles) or len(set(titles)) != len(titles):
        return "cached chapter titles are missing or repeated"
    if any(len(title.split()) > 3 for title in titles):
        return "cached chapter title exceeds the three-word limit"
    try:
        chapter_ids = [int(row["start_id"]) for row in chapters]
    except (KeyError, TypeError, ValueError):
        return "cached chapter anchors are invalid"
    if chapter_ids != sorted(set(chapter_ids)):
        return "cached chapter anchors are repeated or out of order"
    if titles[0] != OPENING_CHAPTER_TITLE.casefold():
        return "cached 00:00 chapter is not a beginning title"
    try:
        validate_public_copy_excludes_official_titles(metadata)
    except ValueError:
        return "cached public copy contains an excluded official movie title"
    return None


_EXPLICIT_MOVIE_INTRO_MEDIA = re.compile(r"\b(?:film|movie|series|show|drama)\b", re.IGNORECASE)
_EXPLICIT_MOVIE_INTRO_ACTION = re.compile(
    r"\b(?:explain\w*|introduc\w*|present\w*|recap\w*|review\w*|cover\w*|talk\w*\s+about|tell\w*\s+about)\b",
    re.IGNORECASE,
)
_EXPLICIT_MOVIE_INTRO_FRAME = re.compile(
    r"\b(?:today|tonight|now|in\s+this\s+(?:video|recap)|i\s+am|i'm|we\s+are|we're|let's)\b",
    re.IGNORECASE,
)
_EXPLICIT_MOVIE_TITLE_CUE = re.compile(r"\b(?:called|named|titled)\b", re.IGNORECASE)


def _looks_like_explicit_movie_introduction(source_text: Any) -> bool:
    """Conservatively protect an explicit film/series introduction from a bad AI removal label."""
    text = re.sub(r"\s+", " ", _clean(source_text))
    return bool(
        _EXPLICIT_MOVIE_INTRO_MEDIA.search(text)
        and _EXPLICIT_MOVIE_INTRO_FRAME.search(text)
        and (_EXPLICIT_MOVIE_INTRO_ACTION.search(text) or _EXPLICIT_MOVIE_TITLE_CUE.search(text))
    )


_BURMESE_GREETING_MODIFIERS = (
    "အားလုံးပဲ", "မိတ်ဆွေတို့", "ခင်ဗျား", "ခင်ဗျာ", "ရှင်တို့", "အားလုံး", "မိတ်ဆွေ", "ရှင်", "နော်",
)


def _is_standalone_burmese_greeting(source_text: Any) -> bool:
    """Detect a greeting-only Burmese opening line already spoken by the GMR package."""
    normalized = re.sub(r"[\s၊။,!?;:'\"“”‘’()\-]+", "", _clean(source_text))
    if "မင်္ဂလာပါ" not in normalized:
        return False
    remainder = normalized.replace("မင်္ဂလာပါ", "", 1)
    for modifier in _BURMESE_GREETING_MODIFIERS:
        remainder = remainder.replace(modifier, "")
    return not remainder


def plan_youtube_metadata(
    ai: Any,
    units: list[dict[str, Any]],
    story_context: dict[str, Any],
    *,
    source_title: str,
    source_duration: float,
    opening_mode: str,
    manual_opening_seconds: float,
    cache_path: Path,
    source_fingerprint: str,
    reuse: bool,
    log: LogFn,
    should_stop: Callable[[], bool],
) -> dict[str, Any]:
    """Generate Burmese upload copy, semantic chapters, and conservative verbal-intro classification."""
    request_key = json.dumps({
        "version": PUBLICATION_METADATA_PROMPT_VERSION,
        "source": source_fingerprint,
        "timestamp_units": _timestamp_units_fingerprint(units),
        "story_context": hashlib.sha256(json.dumps(story_context, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
        "mode": opening_mode,
        "manual_seconds": round(float(manual_opening_seconds), 2),
        "title": source_title,
    }, ensure_ascii=False, sort_keys=True)
    request_fp = hashlib.sha256(request_key.encode("utf-8")).hexdigest()
    if reuse and cache_path.is_file():
        try:
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            if (saved.get("version") == PUBLICATION_METADATA_VERSION
                    and saved.get("prompt_version") == PUBLICATION_METADATA_PROMPT_VERSION
                    and saved.get("request_fingerprint") == request_fp
                    and isinstance(saved.get("metadata"), dict)):
                cached = saved["metadata"]
                issue = _cached_metadata_quality_issue(cached)
                if issue is None:
                    log("♻️ Reused validated story-specific YouTube metadata/chapter draft")
                    return cached
                log(f"⚠️ Rejected YouTube metadata cache: {issue}; requesting a fresh draft")
            else:
                log("ℹ️ YouTube metadata cache version/fingerprint changed; requesting a fresh draft")
        except Exception:
            pass

    if should_stop():
        raise InterruptedError("STOP requested before YouTube metadata planning")
    sample = _metadata_source_sample(units)
    transcript_lines = "\n".join(
        f"ID {int(row['id'])} | {float(row.get('speech_start', 0.0)):.1f}s | {_clean(row.get('source_text'))[:240]}"
        for row in sample
    )
    opening_lines = "\n".join(
        f"ID {int(row['id'])} | {float(row.get('speech_start', 0.0)):.1f}-{float(row.get('speech_end', 0.0)):.1f}s | {_clean(row.get('source_text'))[:240]}"
        for row in units[:24]
    )
    requested_mode = str(opening_mode or "auto").lower()
    target_chapters = _target_chapter_count(source_duration)
    cut_rule = (
        "Auto mode: classify each timestamped source ID by meaning in whatever language the transcript uses; do not "
        "rely on fixed channel names or exact English phrases. Keep the categories mutually exclusive. REMOVE only "
        "channel-specific greetings/host self-introductions, branding, subscribe/like/follow calls, channel promos, "
        "and pure housekeeping such as spoiler warnings or 'watch out/take care'. When the GMR opening is selected, "
        "always REMOVE a standalone Burmese source greeting containing 'မင်္ဂလာပါ' because that greeting is already "
        "in the packaged opening; do not remove later in-story dialogue. KEEP a concise movie/series "
        "introduction as movie_intro_ids: e.g. 'Today I am going to explain an American science fiction mystery "
        "series called Under the Dome.' is a movie introduction, not channel filler; translate its meaning naturally "
        "and keep the official title unchanged. Apply the same semantic distinction to equivalent phrases in other "
        "languages. Never put movie_intro_ids in remove_source_ids. Identify story_start_id as the first actual plot "
        "narration after any retained movie introduction. If one timestamped unit mixes a channel greeting with a "
        "useful movie introduction, prefer retaining it rather than deleting useful film context. Never remove plot, "
        "dialogue, a useful movie introduction, or any content at/after story_start_id. Remove only high-confidence "
        "channel/promo/housekeeping IDs before story_start_id; if uncertain, remove nothing. Confidence must be at "
        "least 0.80 for any removal. A source that starts directly with the story has remove_source_ids=[] and "
        "story_start_id equal to its first ID."
        if requested_mode == "auto" else
        "Do not otherwise classify or remove source lines for this mode. Return an empty remove_source_ids list; the "
        "application still removes a standalone opening Burmese greeting containing 'မင်္ဂလာပါ' whenever the GMR "
        "opening video is selected, because the package already says it."
    )
    prompt = f"""
You are the GMR YouTube metadata and story-chapter planner for a Burmese-language movie recap.
Return one JSON object only. Do not use Markdown.

SOURCE PLATFORM TITLE (private context only; do not copy it into any public field): {source_title}
SOURCE DURATION: {source_duration:.1f} seconds
CHAPTER COUNT TARGET: {target_chapters}
STORY CONTEXT MEMORY: {json.dumps(story_context, ensure_ascii=False)}

EARLY TRANSCRIPT — intro classification only:
{opening_lines}

CHRONOLOGICAL TRANSCRIPT CANDIDATES — use these exact IDs for chapter anchors:
{transcript_lines}

OPENING POLICY: {requested_mode}
INTRO RULE: {cut_rule}

Return keys (the "localizations" key is optional and may be omitted entirely):
{{
  "burmese_title": "A compelling generic 2–6-word Burmese phrase reflecting the central premise/conflict; never the official film title",
  "description_body": "Professional Burmese trailer-style description: 2-3 short paragraphs, curious but factual, no plot spoilers, no invented claims, concise enough to leave space for chapter links and hashtags; never state the official film title. Do not include timestamps; code appends chapters.",
  "localizations": {{"en": {{"title": "Accurate, generic English translation of the Burmese title; no official film name", "description_body": "Accurate English translation of the description that clearly says the recap is narrated in Burmese; no official film name or timestamps"}}}},
  "thumbnail_hook": "A punchy generic 2–5-word Burmese thumbnail phrase, curiosity-provoking and non-spoiler; never the official film title",
  "hashtags": ["#မြန်မာဇာတ်လမ်း", "#BurmeseMovieRecap", "#GMR"],
  "excluded_movie_titles": ["private list of official film title(s) identified from the source; never place these in public copy"],
  "tags": ["3-5 restrained Burmese and natural English search tags, no hashtag spam"],
  "category_id": "1",
  "chapters": [{{"start_id": 1, "title": "Into the Unknown"}}],
  "opening_edit": {{"remove_source_ids": [], "movie_intro_ids": [], "story_start_id": 1, "confidence": 0.0, "reason": "brief evidence from the source-language opening"}}
}}

CHAPTER RULES:
- Aim for 6-8 natural story chapters when runtime allows. Use the supplied CHAPTER COUNT TARGET; for a long recap, do not settle for only 3-4 broad sections. A short source may use fewer only when ten-second spacing or available story units make the target impossible.
- Make chapter boundaries frequent enough to guide the viewer through the story; prefer meaningful turning points and changes in context, not only the opening, midpoint, and ending.
- Use only IDs present in the chronological candidate list, in strictly increasing order. Do not use removed greeting/promo IDs or the brief movie-introduction IDs as chapter starts; the first chapter begins at story_start_id.
- Each chapter title is 1-3 short English words, cinematic and bold in tone, enigmatic/poetic where appropriate, guidance rather than direct plot narration. Do not reveal twists or spoil events. No chapter numbers.
- The first chapter title must identify the 00:00 opening as "The Beginning" (or an equally clear beginning title), not "Welcome" or a GMR title. Never repeat a chapter title.
- Avoid chapter starts less than 10 source seconds apart. Return no duplicate IDs or duplicate chapter labels.
METADATA RULES:
- Write the title and description in natural Burmese. The application appends the exact suffix "{PUBLICATION_TITLE_SUFFIX}" to the title.
- Burmese is the default video language and the primary public metadata. Write for viewers in Myanmar and Burmese-speaking diaspora worldwide, including viewers who may search in English.
- Provide a concise, accurate English localization under localizations.en as an optional discovery aid, not as a replacement for Burmese metadata. The entire localizations key may be omitted; missing English copy must not invalidate otherwise good Burmese metadata. If supplied, state clearly that recap narration is in Burmese.
- Never include the official movie title in the title, description, hashtags, search tags, chapter titles, or thumbnail_hook. Identify the official film name privately in excluded_movie_titles so the application can check for accidental leakage. The source platform title is private context and must not be repeated.
- Make the YouTube title a generic, content-specific few-word hook about the central point, not the official movie name. Make thumbnail_hook shorter and visually legible; do not spoil a twist.
- Return no more than three accurate, relevant hashtags, each beginning with #; avoid keyword stuffing. Search tags are separate from hashtags and must also omit the official name.
- Keep each description body concise (aim for no more than 2,500 UTF-8 bytes) because timestamp chapters and hashtags are appended; the final Burmese and English descriptions must each remain under YouTube's 5,000-byte UTF-8 API limit.
"""
    opening_edit_candidate: dict[str, Any] = {}
    # `source_title` is the source platform's recap/video title, not a reliable official-film-title candidate.
    excluded_title_candidate: list[str] = []
    try:
        data = _gemini_json(ai, prompt, retries=3, log=log)
        if not isinstance(data, dict):
            raise ValueError("Publication metadata response must be a JSON object")
        raw_opening_edit = data.get("opening_edit")
        if isinstance(raw_opening_edit, dict):
            # Keep intro classification independent from metadata-field validation below.
            opening_edit_candidate = dict(raw_opening_edit)
        raw_excluded = data.get("excluded_movie_titles") or data.get("official_movie_titles") or []
        if isinstance(raw_excluded, str):
            raw_excluded = [raw_excluded]
        excluded_title_candidate = (
            [str(value).strip() for value in raw_excluded if str(value).strip()]
            if isinstance(raw_excluded, list) else []
        )
        chapters_raw = data.get("chapters")
        if not isinstance(chapters_raw, list):
            raise ValueError("Publication metadata has no chapters array")
        title = _clean(data.get("burmese_title"))
        description = _clean(data.get("description_body"))
        if not title or not description:
            raise ValueError("Publication metadata omitted title or description")
        if is_generic_fallback_metadata({"title": title, "description_body": description}):
            raise ValueError("AI returned the same generic title and description used by the fallback")
        if not re.search(r"[\u1000-\u109F]", title) or not re.search(r"[\u1000-\u109F]", description):
            raise ValueError("Publication title and description must contain Burmese text")
        if len(title) > 80 or len(description.encode("utf-8")) > 3500:
            raise ValueError("Publication metadata title/body exceeds the safe YouTube draft length")
        localizations_raw = data.get("localizations")
        english_raw = localizations_raw.get("en") if isinstance(localizations_raw, dict) else None
        localizations: dict[str, dict[str, str]] = {}
        if isinstance(english_raw, dict):
            english_title = _clean(english_raw.get("title"))
            english_description = _clean(english_raw.get("description_body"))
            if (english_title and english_description and len(english_title) <= 80
                    and len(english_description.encode("utf-8")) <= 3500):
                localizations = {"en": {"title": english_title, "description_body": english_description}}
            elif english_title or english_description:
                log("ℹ️ Ignored incomplete/oversize optional English localization; Burmese metadata remains valid")
        thumbnail_hook = _clean(data.get("thumbnail_hook") or title)
        if not re.search(r"[\u1000-\u109F]", thumbnail_hook) or len(thumbnail_hook) > 80:
            raise ValueError("Publication metadata thumbnail hook must be short Burmese text")
        chapters = []
        valid_ids = {int(row["id"]) for row in units}
        seen_ids: set[int] = set()
        for raw in chapters_raw:
            if not isinstance(raw, dict):
                continue
            try:
                uid = int(raw.get("start_id"))
            except (TypeError, ValueError):
                continue
            chapter_title = re.sub(r"\s+", " ", _clean(raw.get("title"))).strip()
            if uid not in valid_ids or uid in seen_ids or not chapter_title or len(chapter_title.split()) > 3:
                continue
            chapters.append({"start_id": uid, "title": chapter_title})
            seen_ids.add(uid)
        order = {int(row["id"]): i for i, row in enumerate(units)}
        chapters.sort(key=lambda row: order[row["start_id"]])
        if not chapters or chapters[0]["start_id"] != int(units[0]["id"]):
            chapters.insert(0, {"start_id": int(units[0]["id"]), "title": "The First Shadow"})
        chapters = chapters[:8]
        chapters = _ensure_chapter_density(chapters, units, target_chapters)
        chapters, titles_repaired = _enforce_unique_chapter_titles(chapters)
        if titles_repaired:
            log("⚠️ Repaired repeated chapter labels and set the 00:00 title to ‘The Beginning’")
        if len(chapters) < 3:
            raise ValueError("Publication metadata needs at least three valid chapter anchors")
        hashtags = normalize_hashtags(data.get("hashtags")) or ["#မြန်မာဇာတ်လမ်း", "#ရုပ်ရှင်ဇာတ်လမ်း", "#GMR"]
        meta = {
            "title": title,
            "description_body": description,
            "default_language": "my",
            "localizations": localizations,
            "thumbnail_hook": thumbnail_hook,
            "hashtags": hashtags,
            "excluded_movie_titles": excluded_title_candidate,
            "tags": [str(x).strip() for x in (data.get("tags") or []) if str(x).strip()][:5],
            "category_id": str(data.get("category_id") or "1"),
            "chapters": chapters,
            "opening_edit": dict(data.get("opening_edit") or {}) if isinstance(data.get("opening_edit"), dict) else {},
            "opening_analysis": dict(data.get("opening_edit") or {}) if isinstance(data.get("opening_edit"), dict) else {},
            "generation_status": "ai_generated",
            "chapter_titles_repaired": titles_repaired,
        }
        validate_public_copy_excludes_official_titles({**meta, "localizations": {}})
        if localizations:
            try:
                validate_public_copy_excludes_official_titles(meta)
            except ValueError as exc:
                log(f"ℹ️ Omitted optional English localization because it contains excluded public text ({str(exc)[:120]})")
                meta["localizations"] = {}
    except (GeminiKeyPoolExhaustedError, InterruptedError):
        raise
    except Exception as exc:
        log(f"⚠️ AI YouTube metadata request could not be validated ({str(exc)[:180]}); using a reviewable Burmese fallback")
        meta = _fallback_publication_metadata(source_title, units, source_duration)
        meta["excluded_movie_titles"] = excluded_title_candidate
        if requested_mode == "auto" and opening_edit_candidate:
            meta["opening_edit"] = opening_edit_candidate
            meta["opening_analysis"] = opening_edit_candidate
            meta["opening_classification_status"] = "preserved_from_metadata_response"
            log("🎞️ Preserved the AI opening classification independently; applying its confidence and ID safety checks")

    cut_id: int | None = None
    cut_seconds = 0.0
    resume_seconds = 0.0
    natural_pause_seconds = 0.0
    removed_ids: list[int] = []
    movie_intro_ids: list[int] = []
    story_start_id = int(units[0]["id"]) if units else None
    confidence = 0.0
    ai_reason = ""
    if requested_mode == "replace":
        target = max(0.0, min(float(manual_opening_seconds), max(0.0, source_duration - 12.0)))
        if target > 0.0 and units:
            prior = [row for row in units if float(row.get("speech_end", 0.0)) <= target]
            later = [row for row in units if target < float(row.get("speech_end", 0.0)) <= target + 2.5]
            boundary = (later[0] if later and (not prior or target - float(prior[-1].get("speech_end", 0.0))
                                               > float(later[0].get("speech_end", 0.0)) - target)
                        else (prior[-1] if prior else None))
            candidate_end = float(boundary.get("speech_end", 0.0)) if boundary else 0.0
            if 0.0 < candidate_end < source_duration - 10.0:
                cut_id = int(boundary["id"])
                cut_seconds = candidate_end
        if cut_id is not None:
            removed_ids = [int(row["id"]) for row in units if int(row["id"]) <= cut_id]
            following = next((row for row in units if int(row["id"]) > cut_id), None)
            story_start_id = int(following["id"]) if following else None
            resume_seconds = max(cut_seconds, float(following.get("speech_start", cut_seconds))) if following else cut_seconds
            natural_pause_seconds = max(0.0, resume_seconds - cut_seconds)
    elif requested_mode == "auto" and units:
        raw_edit = meta.get("opening_edit") if isinstance(meta.get("opening_edit"), dict) else {}
        valid_ids = {int(row["id"]) for row in units}
        early_ids = {int(row["id"]) for row in units[:24]}
        try:
            candidate_story_id = int(raw_edit.get("story_start_id"))
            confidence = max(0.0, min(1.0, float(raw_edit.get("confidence", 0.0))))
        except (TypeError, ValueError):
            candidate_story_id = -1
        ai_reason = _clean(raw_edit.get("reason"))[:360]
        raw_movie_ids = raw_edit.get("movie_intro_ids") if isinstance(raw_edit.get("movie_intro_ids"), list) else []
        raw_remove_ids = raw_edit.get("remove_source_ids") if isinstance(raw_edit.get("remove_source_ids"), list) else []
        if candidate_story_id in valid_ids and candidate_story_id in early_ids and confidence >= 0.80:
            movie_intro_ids = sorted({int(value) for value in raw_movie_ids
                                      if str(value).lstrip("+-").isdigit()
                                      and int(value) in early_ids and int(value) < candidate_story_id})
            removed_ids = sorted({int(value) for value in raw_remove_ids
                                  if str(value).lstrip("+-").isdigit()
                                  and int(value) in early_ids and int(value) < candidate_story_id
                                  and int(value) not in movie_intro_ids})
            explicit_intro_ids = sorted({int(row["id"]) for row in units
                                         if int(row["id"]) in early_ids
                                         and int(row["id"]) < candidate_story_id
                                         and _looks_like_explicit_movie_introduction(row.get("source_text"))})
            recovered_intro_ids = sorted(set(explicit_intro_ids) - set(movie_intro_ids))
            if explicit_intro_ids:
                movie_intro_ids = sorted(set(movie_intro_ids) | set(explicit_intro_ids))
                removed_ids = sorted(set(removed_ids) - set(explicit_intro_ids))
            if recovered_intro_ids:
                ai_reason = (f"Safety check retained explicit film/series introduction IDs {recovered_intro_ids} "
                             "as movie_intro_ids instead of removing them. " + ai_reason)
                log(f"🛡️ Opening classification safeguard retained explicit movie-intro IDs {recovered_intro_ids}")
            story_after = [row for row in units if int(row["id"]) >= candidate_story_id
                           and int(row["id"]) not in set(removed_ids)]
            if len(story_after) >= 3:
                story_start_id = candidate_story_id
                prefix_removed: list[dict[str, Any]] = []
                for row in units:
                    if int(row["id"]) in set(removed_ids):
                        prefix_removed.append(row)
                    else:
                        break
                if prefix_removed:
                    cut_id = int(prefix_removed[-1]["id"])
                    cut_seconds = float(prefix_removed[-1].get("speech_end", 0.0))
                    first_retained = next((row for row in units if int(row["id"]) not in set(removed_ids)), None)
                    if first_retained:
                        resume_seconds = max(cut_seconds, float(first_retained.get("speech_start", cut_seconds)))
                        natural_pause_seconds = max(0.0, resume_seconds - cut_seconds)
            else:
                removed_ids, movie_intro_ids = [], []
        if not removed_ids and not movie_intro_ids:
            story_start_id = int(units[0]["id"])
            cut_id, cut_seconds, resume_seconds, natural_pause_seconds = None, 0.0, 0.0, 0.0
    if requested_mode in {"insert", "off"}:
        cut_id, cut_seconds, resume_seconds, natural_pause_seconds = None, 0.0, 0.0, 0.0
        removed_ids, movie_intro_ids = [], []
        story_start_id = int(units[0]["id"]) if units else None

    duplicate_burmese_greeting_ids: list[int] = []
    if requested_mode != "off" and story_start_id is not None:
        for row in units[:8]:
            try:
                unit_id = int(row["id"])
                speech_start = float(row.get("speech_start", 0.0))
            except (TypeError, ValueError):
                continue
            if unit_id > int(story_start_id) or speech_start > 15.0:
                break
            if _is_standalone_burmese_greeting(row.get("source_text")):
                duplicate_burmese_greeting_ids.append(unit_id)
        if duplicate_burmese_greeting_ids:
            greeting_set = set(duplicate_burmese_greeting_ids)
            removed_ids = sorted(set(removed_ids) | greeting_set)
            movie_intro_ids = sorted(set(movie_intro_ids) - greeting_set)
            if int(story_start_id) in greeting_set:
                next_story = next((row for row in units
                                   if int(row["id"]) not in set(removed_ids)
                                   and int(row["id"]) not in set(movie_intro_ids)), None)
                next_retained = next((row for row in units if int(row["id"]) not in set(removed_ids)), None)
                next_start = next_story or next_retained
                story_start_id = int(next_start["id"]) if next_start else None
            prefix_removed: list[dict[str, Any]] = []
            for row in units:
                if int(row["id"]) in set(removed_ids):
                    prefix_removed.append(row)
                else:
                    break
            if prefix_removed:
                cut_id = int(prefix_removed[-1]["id"])
                cut_seconds = float(prefix_removed[-1].get("speech_end", 0.0))
                first_retained = next((row for row in units if int(row["id"]) not in set(removed_ids)), None)
                if first_retained:
                    resume_seconds = max(cut_seconds, float(first_retained.get("speech_start", cut_seconds)))
                    natural_pause_seconds = max(0.0, resume_seconds - cut_seconds)
            log(f"🎙️ Removed duplicate opening Burmese greeting IDs {duplicate_burmese_greeting_ids}; "
                "the selected GMR opening already includes မင်္ဂလာပါ")

    if requested_mode == "auto":
        if removed_ids:
            decision_reason = (f"Source-agnostic opening classification removed channel greeting/promo IDs {removed_ids}; "
                              f"kept movie-introduction IDs {movie_intro_ids}; storyline starts at ID {story_start_id}. "
                              + ai_reason)
        else:
            decision_reason = "No high-confidence channel greeting/promo removal was applied; source speech is preserved. " + ai_reason
    elif requested_mode == "replace":
        decision_reason = "Manual replacement applied through the nearest complete Whisper phrase boundary."
    elif requested_mode == "insert":
        decision_reason = "Always-add mode; every original source line is retained."
    else:
        decision_reason = "Opening disabled; every original source line is retained."
    if duplicate_burmese_greeting_ids:
        decision_reason += (
            f" Standalone Burmese greeting IDs {duplicate_burmese_greeting_ids} were omitted because the selected "
            "GMR opening already includes the greeting."
        )
    if requested_mode == "auto":
        meta["opening_analysis"] = {
            "kind": "channel_intro" if removed_ids else ("story_immediate" if story_start_id == (int(units[0]["id"]) if units else None) else "uncertain"),
            "cut_through_id": cut_id,
            "confidence": confidence,
            "reason": decision_reason,
        }
    meta["opening_edit"] = {
        "remove_source_ids": removed_ids,
        "movie_intro_ids": movie_intro_ids,
        "story_start_id": story_start_id,
        "confidence": confidence,
        "reason": decision_reason,
    }
    meta["opening_decision"] = {
        "mode": requested_mode,
        "cut_through_id": cut_id,
        "cut_source_seconds": round(cut_seconds, 3),
        "resume_source_seconds": round(resume_seconds, 3),
        "natural_pause_seconds": round(natural_pause_seconds, 3),
        "remove_source_ids": removed_ids,
        "movie_intro_ids": movie_intro_ids,
        "story_start_id": story_start_id,
        "story_start_source_seconds": round(next((float(row.get("speech_start", 0.0)) for row in units
                                                    if int(row["id"]) == story_start_id), 0.0), 3) if story_start_id else 0.0,
        "confidence": confidence,
        "reason": decision_reason,
    }
    meta["request_fingerprint"] = request_fp
    _atomic_json(cache_path, {"version": PUBLICATION_METADATA_VERSION,
                              "prompt_version": PUBLICATION_METADATA_PROMPT_VERSION,
                              "request_fingerprint": request_fp, "metadata": meta})
    return meta


def _validate_translation_items(
    source_batch: list[dict[str, Any]],
    payload: Any,
    *,
    log: LogFn | None = None,
) -> list[dict[str, Any]]:
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("Translation response must contain an items array")
    expected = [int(x["id"]) for x in source_batch]
    got: list[int] = []
    by_id: dict[int, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            uid = int(item.get("id"))
        except Exception:
            continue
        if uid in by_id:
            raise ValueError(f"Duplicate translation ID: {uid}")
        tr = _sanitize_translation_text(item.get("translation"))
        if not tr:
            raise ValueError(f"Empty translation ID: {uid}")
        source_row = next((src for src in source_batch if int(src["id"]) == uid), None)
        if source_row is not None and _has_speakable_content(source_row.get("source_text")) and not _has_speakable_content(tr):
            raise ValueError(
                f"Translation ID {uid} contains no speakable words (got {tr!r}); "
                "do not return ellipsis/placeholders"
            )
        by_id[uid] = item
        got.append(uid)
    if got != expected:
        raise ValueError(f"ID mismatch. expected={expected[:3]}...{expected[-3:]} got={got[:3]}...{got[-3:]}")
    out = []
    for src in source_batch:
        uid = int(src["id"])
        raw = by_id[uid]
        # Gemini does not own timing. Older/cached prompt variants may still return a
        # timestamp and models occasionally typo or copy a neighbouring row's value.
        # Never let that discard an otherwise ID-complete translation batch: the
        # locally measured transcript timestamp remains authoritative in ``src``.
        returned_ts = _clean(raw.get("timestamp"))
        if returned_ts and returned_ts != src["timestamp"] and log:
            log(
                f"ℹ️ Ignored Gemini timestamp for ID {uid}: {returned_ts}; "
                f"using local {src['timestamp']}"
            )
        out.append({**src, "translation": _sanitize_translation_text(raw.get("translation"))})
    return out


def translate_batch(
    ai: Any,
    *,
    story_context: dict[str, Any],
    previous_context: list[dict[str, Any]],
    current: list[dict[str, Any]],
    next_context: list[dict[str, Any]],
    log: LogFn,
    _split_depth: int = 0,
    source_language: str = "English",
    original_title: str = "",
) -> list[dict[str, Any]]:
    task_rules = """
You are a CONTEXT-AWARE BURMESE NARRATION TRANSLATOR.
Translate ONLY the CURRENT English items into smooth, natural spoken Burmese that sounds as if it was originally written by a fluent Burmese movie/story narrator.

CORE PRINCIPLE:
Preserve the SOURCE MEANING and VISUAL EVENTS 100%, NOT the original wording or sentence structure.

NATIVE BURMESE NARRATOR STYLE:
- Use natural spoken Burmese narrator phrasing, rhythm, and connectors.
- Avoid stiff word-for-word translation; restructure wording and clause order INSIDE THE SAME ID when needed.
- Keep Burmese pronouns, kinship terms, honorifics, names, and relationships contextually correct in character dialogue.
- For a narrator or channel greeting to the audience, use the gender-neutral Burmese greeting "မင်္ဂလာပါ" only; do not append "ခင်ဗျာ" or "ရှင်" or add a gendered speaker marker. This greeting rule does not change movie-character dialogue.
- Keep dialogue intent and social register natural without turning ordinary speech into formal literary Burmese.

HARD RULES:
1. Do NOT remove, condense away, or omit meaningful source information. Every action, event, object, person, relationship, cause/effect, dialogue, and important visual detail must remain in the same ID.
2. Do NOT translate word-for-word when it sounds stiff or machine-like. You MAY restructure wording and clause order INSIDE THE SAME ID.
3. Small expansion is allowed only for clarity/natural flow; never exaggerate or add unrelated filler.
4. Do not invent plot events, opinions, hooks, intros, outros, or facts. The GMR opening is a supplied audio/video package; the app does not synthesize a separate fixed welcome. Source channel greetings and promos selected for removal are excluded before translation. Translate the retained concise movie introduction and storyline only.
5. Keep every CURRENT ID exactly once, in order. Do not merge or split IDs.
6. Context is READ-ONLY. Never copy events from previous/next context into a current ID.
7. Maintain consistent names, relationships, places, objects, and terminology.
8. Timestamps are local metadata. Return no timestamps.
9. Return JSON only with top-level key "items". Each item must contain integer "id" and non-empty string "translation".
10. NEVER return placeholders such as "...", "…", dashes, empty text, or schema/example text. Every spoken SOURCE row must produce actual target-language narration words.
11. Write EVERY word in Burmese script — no English/Latin words (the Burmese voice cannot read them), EXCEPT the exact original movie title when it appears in the CURRENT SOURCE. Reproduce that title unchanged in its original language and wording; never translate, transliterate, or respell it. This exception overrides the no-Latin-words rule only for that exact title. Translate other generic titles/terms; write names of people, places and techniques in Burmese letters by sound, with one spelling per name.
12. Pronounce initialisms as separate English letter names written in Burmese script, never as one English word: AI = "အေ၊ အိုင်"; CIA = "စီ၊ အိုင်၊ အေ"; GMR = "ဂျီ၊ အမ်၊ အာ". Apply this to real abbreviations, not ordinary words merely typed in capitals (for example, STOP remains a word). Do not output a Latin abbreviation for TTS.
13. A sentence often runs across two IDs. Each ID says only its own source words: never tell the next ID's part early, never say again what the previous ID already said.
14. When a source term is a movie genre, translate its meaning with the approved Burmese glossary below. Never spell an English genre phonetically in Burmese (for example, thriller must be "သည်းထိတ်ရင်ဖို", never "သရိုင်လာ"). Use glossary entries as genre meanings, not as replacement text for a proper name or the exact original movie title.
"""
    task_rules = task_rules.replace("the CURRENT English items", f"the CURRENT {source_language} items")
    prompt = f"""
{task_rules}

STORY CONTEXT MEMORY:
{json.dumps(story_context, ensure_ascii=False)}

APPROVED BURMESE GENRE GLOSSARY — use these exact natural terms when that genre occurs:
{APPROVED_GENRE_GLOSSARY}

ORIGINAL MOVIE TITLE — PRESERVE UNCHANGED IF IT APPEARS IN SOURCE:
{_clean(original_title) or '(not supplied)'}

PREVIOUS CONTEXT (READ-ONLY):
{_translation_lines(previous_context) if previous_context else '(none)'}

CURRENT ITEMS — CONVERT ALL OF THESE, ONE-FOR-ONE:
{_source_lines(current)}

NEXT CONTEXT (READ-ONLY LOOK-AHEAD):
{_source_lines(next_context) if next_context else '(none)'}

CRITICAL OUTPUT ID PROTOCOL:
- CURRENT IDs are immutable SOURCE IDs, not row positions.
- Return exactly {len(current)} items.
- Copy this exact ID sequence without dropping, renumbering, or inventing any ID:
{json.dumps([int(x["id"]) for x in current], ensure_ascii=False)}
- Before responding, verify that items[].id exactly equals that sequence.
"""
    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            payload = _gemini_json(ai, prompt, retries=1, log=log)
            translated = _validate_translation_items(current, payload, log=log)
            _assert_no_adjacent_translation_duplicates(translated, previous_context)
            source_by_id = {int(row["id"]): str(row.get("source_text") or "") for row in current}
            for row in translated:
                uid = int(row["id"])
                row["translation"] = _normalize_approved_genre_translation(
                    source_by_id.get(uid, ""), str(row.get("translation") or ""), original_title,
                )
            title_violations = _title_preservation_violations(translated, original_title)
            if title_violations:
                raise ValueError(
                    "the original movie title was translated or altered for ID(s) "
                    + ", ".join(f"{uid:05d}" for uid in title_violations)
                    + f"; preserve {_clean(original_title)!r} exactly in its original language"
                )
            genre_violations = _genre_translation_violations(current, translated, original_title)
            if genre_violations:
                raise ValueError(
                    "movie genre term(s) do not use the approved natural Burmese glossary: "
                    + "; ".join(genre_violations[:8])
                )
            checked_text = {
                int(item["id"]): _translation_for_script_checks(item, original_title)
                for item in translated
            }
            stray = [f"ID {int(x['id']):05d}: {' '.join(_foreign_letters(checked_text[int(x['id'])]))}"
                     for x in translated if _foreign_letters(checked_text[int(x["id"])] )]
            if stray and attempt < 3:  # the last answer is kept; build() drops the letters and logs the line
                raise ValueError("letters of another script inside the Burmese (" + "; ".join(stray) +
                                 "); write every word in Burmese script")
            english = [f"ID {int(x['id']):05d}: {', '.join(_latin_words(checked_text[int(x['id'])]))}"
                       for x in translated if _latin_words(checked_text[int(x["id"])] )]
            notes = [f"ID {int(x['id']):05d}" for x in translated if _note_text(x["translation"])]
            repeats = find_repeated_next_lines(translated, previous_context)
            twice = find_near_duplicates(translated, previous_context)
            slid = _slid_runs(translated, next_context[0].get("source_text") if next_context else None)
            if (english or notes or repeats or twice or slid) and attempt < 3:   # the last answer is kept
                problems = []
                if english:
                    problems.append("English words inside the Burmese (" + "; ".join(english[:10]) + "): write them "
                                    "in Burmese script — translate titles and terms, write names by sound")
                if notes:
                    problems.append("a note instead of narration (" + ", ".join(notes) + "): write the narration of "
                                    "that ID's own source words - even when the source is only the end of a sentence, "
                                    "say those words; never a remark such as '(continuation of the previous sentence)' "
                                    "and nothing only inside brackets")
                if repeats:
                    problems.append("the same words twice (" + ", ".join(f"ID {b:05d} repeats the end of ID {a:05d}"
                                                                         for a, b in repeats) + "): a sentence split "
                                    "across two IDs - each ID says only its own source words, never the next ID's")
                if twice:
                    problems.append("the same thing said twice (" + ", ".join(f"IDs {a:05d} and {b:05d}" for a, b in twice)
                                    + " say much the same): each ID says only its own source line")
                if slid:
                    problems.append("lines slid one ID early (" + ", ".join(f"IDs {a:05d}-{b:05d}" for a, b in slid)
                                    + " each say the NEXT ID's source words): every ID translates its own source line")
                raise ValueError("; ".join(problems))
            return translated
        except GeminiKeyPoolExhaustedError:
            raise
        except Exception as exc:
            last = exc
            log(f"⚠️ Translation validation attempt {attempt}/3 failed: {exc}")
            exact_ids = [int(x["id"]) for x in current]
            prompt += (
                f"\n\nCORRECTION REQUIRED: Previous response was invalid because: {exc}. "
                f"Return the full CURRENT batch again with exactly {len(exact_ids)} items. "
                f"The exact items[].id sequence MUST be {json.dumps(exact_ids, ensure_ascii=False)}. "
                "Do not omit the final ID, renumber rows, or merge adjacent IDs."
            )

    # V26 translation-ID resilience: V23's short local-sync segmentation creates many
    # more IDs per long video.  Some Gemini responses occasionally omit the last row
    # of an otherwise-correct 40-item translation batch (for example 401..439 instead
    # of 401..440).  After the normal retries, split only this failed batch into smaller
    # windows and translate those same source IDs.  Completed checkpoints, timestamps,
    # segmentation, narration mode, TTS, and Smart Sync remain unchanged.
    if len(current) > 6:
        mid = len(current) // 2
        left_rows = current[:mid]
        right_rows = current[mid:]
        expected_ids = [int(x["id"]) for x in current]
        prefix = "   " * _split_depth
        log(
            f"{prefix}↪️ Translation ID protocol fallback — splitting IDs "
            f"{expected_ids[0]:05d}–{expected_ids[-1]:05d} into "
            f"{len(left_rows)} + {len(right_rows)} smaller translation window(s)"
        )
        context_limit = max(1, len(previous_context) or 6)
        lookahead_limit = max(6, len(next_context) or 0)
        left_next = (right_rows + list(next_context or []))[:lookahead_limit]
        translated_left = translate_batch(
            ai,
            story_context=story_context,
            previous_context=list(previous_context or [])[-context_limit:],
            current=left_rows,
            next_context=left_next,
            log=log,
            _split_depth=_split_depth + 1,
            source_language=source_language,
            original_title=original_title,
        )
        right_prev = (list(previous_context or []) + translated_left)[-context_limit:]
        translated_right = translate_batch(
            ai,
            story_context=story_context,
            previous_context=right_prev,
            current=right_rows,
            next_context=list(next_context or []),
            log=log,
            _split_depth=_split_depth + 1,
            source_language=source_language,
            original_title=original_title,
        )
        combined = translated_left + translated_right
        _assert_no_adjacent_translation_duplicates(combined, list(previous_context or []))
        _assert_speakable_translation_items(combined)
        return combined

    raise RuntimeError(f"Translation batch could not be validated: {last}")


def audit_and_repair_batch(
    ai: Any,
    translated: list[dict[str, Any]],
    *,
    story_context: dict[str, Any],
    previous_context: list[dict[str, Any]] | None = None,
    next_context: list[dict[str, Any]] | None = None,
    log: LogFn,
    original_title: str = "",
) -> list[dict[str, Any]]:
    """Mandatory per-ID ownership/completeness audit; only failed rows may be rewritten.

    V24 hardens the audit protocol for V23's larger ID numbers.  Gemini occasionally
    renumbered a late batch (for example IDs 01018-01055) as small local IDs even
    though the translation itself had already passed validation.  We now anchor the
    prompt to the exact current IDs and, if the model still returns the wrong ID set,
    automatically re-audit the *same translated rows* in smaller windows.  Translation,
    timestamps, segmentation, TTS and Smart Sync are not changed by this fallback.
    """
    previous_context = list(previous_context or [])
    next_context = list(next_context or [])
    target_name = "Burmese/Myanmar narrator output"

    def _audit_window(
        current_rows: list[dict[str, Any]],
        prev_rows: list[dict[str, Any]],
        next_rows: list[dict[str, Any]],
        *,
        depth: int = 0,
    ) -> list[dict[str, Any]]:
        expected_ids = [int(item["id"]) for item in current_rows]
        if not expected_ids:
            return []
        exact_ids_json = json.dumps(expected_ids, ensure_ascii=False)
        sample_checks = [{"id": expected_ids[0], "status": "pass"}]
        if len(expected_ids) > 1:
            sample_checks.append({
                "id": expected_ids[1],
                "status": "repair",
                "translation": f"complete corrected output for ID {expected_ids[1]} only",
            })
        sample_json = json.dumps({"checks": sample_checks}, ensure_ascii=False)
        base_prompt = f"""
You are a STRICT SENTENCE-LOCKED TRANSLATION AUDITOR.
Audit the {target_name}. Every action/fact/object/dialogue/detail must remain inside the same ID as its SOURCE.
PREVIOUS and NEXT context are READ-ONLY. This is never a summarization task.
If the CURRENT SOURCE contains this exact original movie title, its Burmese narration must retain the title unchanged in the original language. Never translate or transliterate it: {_clean(original_title) or '(not supplied)'}.
When a source uses a movie genre, require its approved natural Burmese meaning from this glossary; never accept phonetic spelling of the English genre:
{APPROVED_GENRE_GLOSSARY}

CRITICAL ID PROTOCOL:
- CURRENT IDs are SOURCE IDs, not positions and not local row numbers.
- NEVER renumber, restart, shorten, substitute, or invent IDs.
- Copy each CURRENT ID exactly as printed, including large IDs above 999.
- Return exactly {len(expected_ids)} checks.
- The exact required CURRENT ID sequence is: {exact_ids_json}

For EVERY CURRENT ID check:
- semantic completeness: no meaningful source information omitted or condensed away;
- no event borrowed from previous/next IDs;
- no shifted chain where a row translates another row;
- no adjacent duplicate/near-duplicate outputs for different sources;
- natural spoken narrator style, stable names/pronouns, and no invented information.

Return JSON ONLY with every CURRENT ID once and in the exact sequence above.
Example shape using ACTUAL IDs from this batch:
{sample_json}
Use status=pass to preserve a good translation byte-for-byte. Use repair only when necessary.

STORY CONTEXT:
{json.dumps(story_context, ensure_ascii=False)}

PREVIOUS APPROVED CONTEXT (READ-ONLY):
{_translation_lines(prev_rows) if prev_rows else '(none)'}

CURRENT ITEMS TO AUDIT:
{_translation_lines(current_rows)}

NEXT SOURCE CONTEXT (READ-ONLY):
{_source_lines(next_rows) if next_rows else '(none)'}

FINAL ID CHECK BEFORE YOU RESPOND:
Your checks[].id list MUST equal exactly: {exact_ids_json}
"""
        prompt = base_prompt
        last_error: Exception | None = None
        for attempt in range(1, 3):
            try:
                payload = _gemini_json(ai, prompt, retries=2, log=log)
                checks = payload.get("checks") if isinstance(payload, dict) else None
                if not isinstance(checks, list):
                    raise ValueError("audit response must contain a checks array")
                got_ids: list[int] = []
                by_id = {int(item["id"]): dict(item) for item in current_rows}
                repaired = 0
                for check in checks:
                    if not isinstance(check, dict):
                        raise ValueError("every audit check must be an object")
                    uid = int(check.get("id"))
                    got_ids.append(uid)
                    status = _clean(check.get("status")).lower()
                    if status == "pass":
                        continue
                    if status != "repair":
                        raise ValueError(f"invalid audit status for ID {uid}: {status}")
                    replacement = _clean(check.get("translation"))
                    if uid not in by_id or not replacement:
                        raise ValueError(f"missing repair translation for ID {uid}")
                    by_id[uid]["translation"] = replacement
                    repaired += 1
                if got_ids != expected_ids:
                    raise ValueError(f"audit ID mismatch expected={expected_ids} got={got_ids}")
                audited = [by_id[uid] for uid in expected_ids]
                title_violations = _title_preservation_violations(audited, original_title)
                if title_violations:
                    raise ValueError(
                        "original movie title was changed in IDs "
                        + ", ".join(f"{uid:05d}" for uid in title_violations)
                        + f"; preserve {_clean(original_title)!r} unchanged"
                    )
                _assert_no_adjacent_translation_duplicates(audited, prev_rows)
                _assert_speakable_translation_items(audited)
                prefix = "   " * depth
                log(
                    f"{prefix}🛠️ Sentence-lock audit repaired {repaired} item(s)"
                    if repaired else
                    f"{prefix}✅ Sentence-lock audit: every ID passed"
                )
                return audited
            except GeminiKeyPoolExhaustedError:
                raise
            except Exception as exc:
                last_error = exc
                prefix = "   " * depth
                log(f"{prefix}⚠️ Sentence-lock audit attempt {attempt}/2 failed: {exc}")
                prompt = (
                    base_prompt
                    + f"\n\nCORRECTION REQUIRED: {exc}. "
                      f"Return the full checks array for every CURRENT ID. "
                      f"The exact ID list is {exact_ids_json}; do not renumber it."
                )

        # V23 creates roughly twice as many short local-sync IDs as the older planner.
        # If a large late batch still confuses Gemini's audit response, preserve the
        # already-validated translations and audit them in smaller windows instead of
        # aborting the whole multi-hour job.
        if len(current_rows) > 6:
            mid = len(current_rows) // 2
            left_rows = current_rows[:mid]
            right_rows = current_rows[mid:]
            prefix = "   " * depth
            log(
                f"{prefix}↪️ Audit ID protocol fallback — splitting IDs "
                f"{expected_ids[0]:05d}–{expected_ids[-1]:05d} into "
                f"{len(left_rows)} + {len(right_rows)} smaller audit window(s)"
            )
            context_limit = max(1, len(previous_context) or 6)
            left_next = (right_rows + next_rows)[:max(6, len(next_context) or 0)]
            audited_left = _audit_window(
                left_rows,
                prev_rows[-context_limit:],
                left_next,
                depth=depth + 1,
            )
            right_prev = (prev_rows + audited_left)[-context_limit:]
            audited_right = _audit_window(
                right_rows,
                right_prev,
                next_rows,
                depth=depth + 1,
            )
            combined = audited_left + audited_right
            _assert_no_adjacent_translation_duplicates(combined, prev_rows)
            _assert_speakable_translation_items(combined)
            return combined

        raise RuntimeError(f"Sentence-lock translation audit could not be validated: {last_error}")

    return _audit_window(translated, previous_context, next_context)

def make_translation_plan(
    units: list[dict[str, Any]], video_duration: float, *, source_title: str,
    transcript: dict[str, Any], story_context: dict[str, Any], source_start_time: float = 0.0,
    video_boundaries: dict[int, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    # V32 global Smart Sync boundary: the original V2 visual-timing policy is used
    # by all source modes. Speech timestamps stay authoritative; only visual coverage
    # is expanded so gaps are split at midpoint and the source timeline stays contiguous.
    covered = assign_full_coverage_boundaries(units, video_duration, source_start_time=source_start_time)
    if video_boundaries:
        for unit in covered:
            bounds = video_boundaries.get(int(unit["id"]))
            if bounds and len(bounds) == 2:
                start = max(0.0, min(float(video_duration), float(bounds[0])))
                end = max(start, min(float(video_duration), float(bounds[1])))
                if end - start >= 0.05:
                    unit["video_start"], unit["video_end"] = round(start, 3), round(end, 3)
    segments = []
    for unit in covered:
        tr = _clean(unit.get("translation"))
        if not tr:
            raise RuntimeError(f"Missing translation for ID {unit.get('id')}")
        if _has_speakable_content(unit.get("source_text")) and not _has_speakable_content(tr):
            raise RuntimeError(
                f"Invalid non-speech translation for ID {unit.get('id')}: {tr!r}. "
                "Translation must be regenerated before TTS."
            )
        source_ids = [int(value) for value in (unit.get("source_transcript_ids") or [unit["source_transcript_id"]])]
        segments.append({
            "source_segment_ids": source_ids,
            "atomic_id": int(unit["id"]),
            "gemini_start": round(float(unit["speech_start"]), 3),
            "gemini_end": round(float(unit["speech_end"]), 3),
            "timestamp": unit["timestamp"],
            "video_start": round(float(unit["video_start"]), 3),
            "video_end": round(float(unit["video_end"]), 3),
            "source_text": unit["source_text"],
            "narration": tr,
            "translation": tr,
            "semantic_boundary": str(unit.get("semantic_boundary") or ""),
            "forced_boundary": bool(unit.get("forced_boundary", False)),
            "visual_reason": "V2-style local timestamp translation anchor",
        })
    return {
        "planner_mode": PLANNER_MODE,
        "translation_task": True,
        "summary_task": False,
        "original_title": source_title,
        "source_duration": round(float(video_duration), 3),
        "transcript_backend": transcript.get("backend", ""),
        "transcript_model": transcript.get("model", ""),
        "transcript_language": transcript.get("language", ""),
        "story_context": story_context,
        "segments": segments,
    }


def _job_segmentation_profile(state_file: Path, translations_file: Path) -> str:
    """Whole sentences for a new job; a job whose translation was started with 4-6 s lines keeps them."""
    for path in (translations_file,):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if str(saved.get("segmentation_profile") or "") == SHORT_SEGMENTATION_PROFILE:
            return SHORT_SEGMENTATION_PROFILE
    return SEGMENTATION_PROFILE


class RecapPlanBuilder:
    """Narrator video in any language (English by small.en, others by the multilingual model) → timestamp-locked
    Burmese narration plan (narrator-only source)."""

    def __init__(
        self,
        *,
        runtime_root: str,
        gemini_env_path: str = "",
        ffprobe_path: str,
        log: LogFn,
        progress: ProgressFn,
        should_stop: Callable[[], bool],
        translation_batch_max_items: int = 40,
        story_context_batch_max_items: int = 80,
        context_overlap: int = 6,
        lookahead: int = 6,
        translation_audit: bool = True,
        atomic_max_duration: float = 5.6,
        atomic_target_duration: float = 4.2,
        gemini_request_timeout_seconds: int = 120,
        gemini_text_model: str = "gemini-3.5-flash",
        source_language: str = "auto",
        whisper_model_other: str = WHISPER_MODEL_OTHER,
        opening_mode: str = "auto",
        opening_replace_seconds: float = 4.0,
        opening_asset_path: str = "",
        opening_audio_path: str = "",
    ):
        self.source_language = str(source_language or "auto").strip().lower()
        self.whisper_model_other = str(whisper_model_other or WHISPER_MODEL_OTHER).strip()
        self.runtime_root = Path(runtime_root).resolve()
        self.gemini_env_path = Path(gemini_env_path).expanduser().resolve() if str(gemini_env_path or "").strip() else None
        self.ffprobe = ffprobe_path
        # Prefer ffmpeg next to ffprobe; fallback to PATH.
        fp = Path(ffprobe_path)
        sibling = fp.with_name("ffmpeg.exe" if fp.suffix.lower() == ".exe" else "ffmpeg")
        self.ffmpeg = str(sibling) if sibling.is_file() else (shutil.which("ffmpeg") or "ffmpeg")
        self.log = log
        self.progress = progress
        self.should_stop = should_stop
        self.translation_batch_max_items = max(5, int(translation_batch_max_items))
        self.story_context_batch_max_items = max(10, int(story_context_batch_max_items))
        self.context_overlap = max(0, int(context_overlap))
        self.lookahead = max(0, int(lookahead))
        self.translation_audit = bool(translation_audit)
        self.atomic_max_duration = max(4.0, float(atomic_max_duration))
        self.atomic_target_duration = max(2.5, min(float(atomic_target_duration), self.atomic_max_duration))
        self.gemini_request_timeout_seconds = max(30, min(int(gemini_request_timeout_seconds), 600))
        self.gemini_text_model = _clean(gemini_text_model) or "gemini-3.5-flash"
        mode = str(opening_mode or "auto").strip().lower()
        self.opening_mode = mode if mode in {"auto", "insert", "replace", "off"} else "auto"
        self.opening_replace_seconds = max(0.0, min(float(opening_replace_seconds), 300.0))
        self.opening_asset_path = str(opening_asset_path or "").strip()
        self.opening_audio_path = str(opening_audio_path or "").strip()

    def _validate_runtime(self) -> None:
        required = [
            self.runtime_root / "services" / "whisper_service.py",
            self.runtime_root / "services" / "ai_service.py",
        ]
        missing = [str(p) for p in required if not p.is_file()]
        if missing:
            raise FileNotFoundError("Bundled runtime မပြည့်စုံပါ:\n" + "\n".join(missing))

    @staticmethod
    def _release_whisper_gpu(whisper_obj: Any) -> None:
        try:
            if hasattr(whisper_obj, "_model"):
                whisper_obj._model = None
        except Exception:
            pass
        try:
            del whisper_obj
        except Exception:
            pass
        gc.collect()

    def _detect_language(self, source: Path, job_dir: Path) -> str:
        """Auto-detect: the multilingual base model listens to the first 8 minutes (speech only)."""
        cache = job_dir / "language_detect.json"
        stat = source.stat()
        stamp = f"{source}|{stat.st_size}|{int(stat.st_mtime)}"
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("source") == stamp and saved.get("language"):
                self.log(f"🌐 Source language: {source_language_name(saved['language'])} (detected before)")
                return str(saved["language"])
        except Exception:
            pass
        self.log("🌐 Source language: Auto-detect — Whisper listens to the first minutes...")
        sample = job_dir / "_language_sample_16k.wav"
        subprocess.run([self.ffmpeg, "-y", "-v", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000",
                        "-t", "480", str(sample)], check=True)
        whisper_mod = _load_module("timestamp_whisper_service", self.runtime_root / "services" / "whisper_service.py")
        runtime_cfg = _load_runtime_config(self.runtime_root)
        detector = whisper_mod.WhisperTimestampService(
            model_size=WHISPER_DETECT_MODEL,
            backend="faster-whisper",
            device=str(runtime_cfg.get("whisper_device", os.getenv("WHISPER_DEVICE", "cuda"))),
            compute_type=str(runtime_cfg.get("whisper_compute_type", os.getenv("WHISPER_COMPUTE_TYPE", "float16"))),
        )
        try:
            language, probability = detector.detect_language(str(sample))
        finally:
            self._release_whisper_gpu(detector)
            sample.unlink(missing_ok=True)
        self.log(f"🌐 Source language: {source_language_name(language)} ({language}, {probability:.0%} sure)"
                 + ("" if probability >= 0.6 else " — not sure: if this is wrong, choose the language in Source language"))
        if language == "ur":
            # Spoken Hindi and Urdu are one language to Whisper's ear: a Hindi recap was "Urdu, 51% sure" and came
            # out in Urdu letters without sentence marks. Auto-detect writes it as Hindi; choose Urdu to keep Urdu.
            language = "hi"
            self.log("🌐 Hindi / Urdu: written as Hindi (choose Urdu in Source language for Urdu letters)")
        if language == "my":
            raise RuntimeError("ဒီဗီဒီယိုက မြန်မာစကား ဖြစ်နေပါတယ် — မြန်မာ narration ပြန်လုပ်စရာ မလိုပါဘူး။ "
                               "ဘာသာ မှားရင် Source language မှာ ရွေးပြီး START ပြန်နှိပ်ပါ။\n"
                               "The video already speaks Burmese. If that is wrong, choose its language in Source language.")
        _atomic_json(cache, {"source": stamp, "language": language, "probability": round(float(probability), 3)})
        return language

    def _pick_whisper(self, source: Path, job_dir: Path, transcript_file: Path, reuse: bool) -> tuple[str, str]:
        """(model, language): a transcript this job already has decides (an old English job keeps its transcript
        and translation), then the chosen language, then Auto-detect."""
        choice = self.source_language
        if reuse and transcript_file.is_file():
            try:
                saved = json.loads(transcript_file.read_text(encoding="utf-8"))
                language, model = str(saved.get("language") or "").lower(), str(saved.get("model") or "")
                if language and model and choice in ("auto", language):
                    return model, language
            except Exception:
                pass
        if choice != "auto":
            return whisper_choice(choice, self.whisper_model_other)
        return whisper_choice(self._detect_language(source, job_dir), self.whisper_model_other)

    def build(self, *, source: Path, job_dir: Path, source_title: str = "", reuse: bool = True) -> tuple[Path, dict[str, Any]]:
        self._validate_runtime()
        source = source.resolve()
        original_title = _clean(source_title or source.stem)
        job_dir.mkdir(parents=True, exist_ok=True)
        bgm_catalog = load_bgm_catalog(Path(__file__).resolve().parents[1])
        bgm_library_fingerprint = str(bgm_catalog.get("fingerprint") or "")
        bgm_checkpoint_file = job_dir / "bgm_cue_plan.json"
        transcript_file = job_dir / "whisper_transcript.json"
        transcript_edit_baseline_file = job_dir / "whisper_transcript_edit_baseline.json"
        whisper_model, whisper_language = self._pick_whisper(source, job_dir, transcript_file, reuse)
        language_name = source_language_name(whisper_language)
        direction = f"{whisper_language}_to_mm"          # "en_to_mm" as before for English
        transcript_text_file = job_dir / "whisper_transcript.txt"
        atomic_file = job_dir / "atomic_units.json"
        context_file = job_dir / "story_context.json"
        context_checkpoint_file = job_dir / "story_context_checkpoint.json"
        translations_file = job_dir / "timestamp_translations.json"
        publication_metadata_file = job_dir / "youtube_metadata_draft.json"
        plan_file = job_dir / "smart_sync_plan.json"
        state_file = job_dir / "planner_checkpoint.json"
        opening_video_exists = bool(self.opening_asset_path and Path(self.opening_asset_path).is_file())
        opening_audio_exists = bool(self.opening_audio_path and Path(self.opening_audio_path).is_file())
        effective_opening_mode = self.opening_mode if opening_video_exists and opening_audio_exists else "off"
        if self.opening_mode != "off" and effective_opening_mode == "off":
            missing = "video" if not opening_video_exists else "separate Startaudio MP3"
            self.log(f"⚠️ GMR opener disabled because its {missing} asset is missing")
        fp = _source_fingerprint_for_mode(
            source, PLANNER_MODE + "|" + direction + f"|whisper:{whisper_model}:{whisper_language}")
        segmentation_profile = _job_segmentation_profile(state_file, translations_file)
        sentence_lines = segmentation_profile == SEGMENTATION_PROFILE

        if reuse and plan_file.is_file() and transcript_file.is_file() and state_file.is_file():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
                plan = json.loads(plan_file.read_text(encoding="utf-8"))
                if (
                    state.get("source_fingerprint") == fp
                    and state.get("plan_ready") is True
                    and state.get("planner_mode") == PLANNER_MODE
                    and plan.get("planner_mode") == PLANNER_MODE
                    and str(state.get("segmentation_profile") or "") == segmentation_profile
                    and str(plan.get("segmentation_profile") or "") == segmentation_profile
                    and str(state.get("boundary_profile") or "") == BOUNDARY_PROFILE
                    and str(plan.get("boundary_profile") or "") == BOUNDARY_PROFILE
                    and int(plan.get("bgm_plan_version", 0) or 0) == BGM_PLAN_VERSION
                    and plan.get("translation_title_guard_version") == TITLE_PRESERVATION_VERSION
                    and _clean(plan.get("original_movie_title")) == original_title
                    and str(plan.get("bgm_library_fingerprint") or "") == bgm_library_fingerprint
                    and isinstance(plan.get("bgm_cues"), list)
                    and int(plan.get("publication_metadata_version", 0) or 0) == PUBLICATION_METADATA_VERSION
                    and plan.get("translation_prompt_version") == TRANSLATION_PROMPT_VERSION
                    and plan.get("opening_mode") == effective_opening_mode
                    and round(float(plan.get("opening_replace_seconds", 0.0)), 2) == round(self.opening_replace_seconds, 2)
                    and isinstance(plan.get("youtube_metadata"), dict)
                    and (job_dir / "youtube_metadata_draft.json").is_file()
                ):
                    if _plan_has_speakable_narration(plan):
                        self.log("♻️ Timestamp transcript + Translation plan reuse")
                        self.progress(6, 6, "Plan reused")
                        return plan_file, plan
                    self.log("⚠️ Cached Smart Sync plan contains non-speech/placeholder narration; rebuilding translation from safe checkpoint")
            except Exception:
                pass

        duration = _probe_video_duration(self.ffprobe, source)
        audio_duration = _probe_audio_duration(self.ffprobe, source)
        self.log(f"🎬 Source: {source}")
        self.log(f"⏱️ Video duration (MASTER): {duration:.3f}s")
        if audio_duration is not None:
            self.log(f"🎧 Source audio duration: {audio_duration:.3f}s")
            if audio_duration > duration + 1.0:
                self.log(f"⚠️ Audio tail detected: +{audio_duration-duration:.3f}s beyond video; transcription audio preparation will trim it.")

        whisper_mod = _load_module("timestamp_whisper_service", self.runtime_root / "services" / "whisper_service.py")
        ai_mod = _load_module("timestamp_ai_service", self.runtime_root / "services" / "ai_service.py")

        env_file = self.gemini_env_path
        key_pool: list[tuple[str, str]] = []
        if env_file and env_file.is_file():
            from dotenv import dotenv_values, load_dotenv
            load_dotenv(env_file, override=True)
            self.log(f"🔑 Gemini .env loaded: {env_file}")
            env_values = dotenv_values(env_file)
            seen_keys: set[str] = set()
            # Every GEMINI_IMAGE_PROJECT_<N>_KEY in numeric order, else GEMINI_API_KEY.
            numbers = sorted(
                int(m.group(1)) for m in (re.fullmatch(r"GEMINI_IMAGE_PROJECT_(\d+)_KEY", str(k or "").strip())
                                          for k in env_values) if m)
            for number in numbers:
                label = f"GEMINI_IMAGE_PROJECT_{number}_KEY"
                key = str(env_values.get(label) or "").strip()
                if key and key not in seen_keys:
                    key_pool.append((label, key))
                    seen_keys.add(key)
            if not key_pool:
                key = str(env_values.get("GEMINI_API_KEY") or "").strip()
                if key:
                    key_pool.append(("GEMINI_API_KEY", key))
        if not key_pool:
            inherited_key = str(os.getenv("GEMINI_API_KEY") or "").strip()
            if inherited_key:
                key_pool.append(("GEMINI_API_KEY", inherited_key))
        openrouter_key = str(os.getenv("OPENROUTER_API_KEY") or os.getenv("AI_API_KEY") or "").strip()
        if not key_pool and not openrouter_key:
            raise RuntimeError("AI API key missing: set GEMINI_API_KEY or OPENROUTER_API_KEY in .env")
        if key_pool:
            os.environ["GEMINI_API_KEY"] = key_pool[0][1]
        os.environ["GEMINI_TEXT_MODEL"] = self.gemini_text_model
        if key_pool:
            self.log(f"Gemini key pool ready - {len(key_pool)} key(s) | translation only ({language_name} source uses local Whisper {whisper_model})")
        else:
            self.log(f"OpenRouter fallback ready | translation only ({language_name} source uses local Whisper {whisper_model})")

        transcript = None
        if reuse and transcript_file.is_file() and state_file.is_file():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
                if state.get("source_fingerprint") == fp and state.get("transcript_ready") is True:
                    candidate = json.loads(transcript_file.read_text(encoding="utf-8"))
                    if (
                        candidate.get("backend") in {"faster-whisper", "openai-whisper"}
                        and candidate.get("model") == whisper_model
                        and str(candidate.get("language") or "").lower().startswith(whisper_language.lower())
                    ):
                        transcript = candidate
                        if not transcript_text_file.is_file():
                            transcript_text_file.write_text(str(transcript.get("text") or ""), encoding="utf-8")
                        self.log("♻️ Full local Whisper transcript reuse")
            except Exception:
                transcript = None

        if transcript is None:
            if self.should_stop():
                raise InterruptedError("STOP requested before local Whisper")
            runtime_cfg = _load_runtime_config(self.runtime_root)
            self.log(f"🌐 {language_name} → Myanmar | Local Whisper language={whisper_language} | model={whisper_model}")
            self.progress(0, 6, "Whisper timestamp transcript")
            self.log("🎙️ [1/6] Local Whisper — full video timestamp transcript...")
            whisper = whisper_mod.WhisperTimestampService(
                model_size=whisper_model,
                backend=str(runtime_cfg.get("whisper_backend", os.getenv("WHISPER_BACKEND", "auto"))),
                device=str(runtime_cfg.get("whisper_device", os.getenv("WHISPER_DEVICE", "cuda"))),
                compute_type=str(runtime_cfg.get("whisper_compute_type", os.getenv("WHISPER_COMPUTE_TYPE", "float16"))),
                language=whisper_language,
            )
            whisper_media = _prepare_whisper_audio(self.ffmpeg, source, job_dir, duration, self.log)
            transcript = whisper.transcribe(str(whisper_media), duration)
            transcript["source_title"] = source_title or source.stem
            transcript["backend"] = transcript.get("backend") or "faster-whisper"
            transcript["model"] = whisper_model
            transcript["language"] = whisper_language
            _atomic_json(transcript_file, transcript)
            _atomic_json(transcript_edit_baseline_file, transcript)
            transcript_text_file.write_text(str(transcript.get("text") or ""), encoding="utf-8")
            self.log(f"✅ Whisper raw segments: {len(transcript.get('segments') or [])}")
            self.log(f"📝 Raw transcript: {transcript_text_file.name}")
            self._release_whisper_gpu(whisper)

        _check_heard_speech(transcript, transcript_text_file.name, language_name)   # before any Gemini request
        self.log("✅ Narrator source: all transcript speech kept; original V2 Smart Sync boundaries")
        self.log("✂️ Lines: whole sentences (a line ends at a sentence end)" if sentence_lines else
                 "✂️ Lines: 4-6 s (this job was started that way; a new job uses whole sentences)")
        units = atomicize_timestamp_segments(
            transcript,
            max_duration=self.atomic_max_duration,
            target_duration=self.atomic_target_duration,
            sentence_locked=sentence_lines,
            segment_breaks=whisper_language != "en",
        )
        units = _filter_local_whisper_artifact_units(units, transcript, log=self.log)
        if not units:
            raise RuntimeError("Timestamp transcript units မရှိပါ။")
        _atomic_json(atomic_file, {
            "planner_mode": PLANNER_MODE,
            "segmentation_profile": segmentation_profile,
            "units": units,
        })
        forced_units = sum(1 for unit in units if unit.get("forced_boundary"))
        durations = [max(0.0, float(unit["speech_end"]) - float(unit["speech_start"])) for unit in units]
        avg_duration = (sum(durations) / len(durations)) if durations else 0.0
        self.log(
            f"🧩 V2-style local sync units: {len(units)} | avg={avg_duration:.2f}s | "
            + (f"whole sentences (max {SENTENCE_UNIT_HARD:.0f}s)" if sentence_lines else
               f"target={self.atomic_target_duration:.1f}s max={self.atomic_max_duration:.1f}s")
            + f" | forced={forced_units}"
        )

        _atomic_json(state_file, {
            "version": 5,
            "planner_mode": PLANNER_MODE,
            "segmentation_profile": segmentation_profile,
            "boundary_profile": BOUNDARY_PROFILE,
            "source_fingerprint": fp,
            "source_path": str(source),
            "translation_direction": direction,
            "transcript_backend": "faster-whisper",
            "transcript_ready": True,
            "plan_ready": False,
        })

        if self.should_stop():
            raise InterruptedError("STOP requested after timestamp transcription")

        with _pushd(self.runtime_root):
            ai = ai_mod.AIService()
            self.log(f"AI provider: {getattr(ai, 'provider', 'gemini')} | primary model: {ai.text_model}")
            if getattr(ai, "provider", "gemini") == "gemini":
                _configure_gemini_key_pool_from_sdk(
                    ai,
                    key_pool,
                    log=self.log,
                    request_timeout_seconds=self.gemini_request_timeout_seconds,
                )
            else:
                ai._recap_active_key_label = str(getattr(ai, "api_key", "AI_API_KEY"))[:12] + "..."
                ai._recap_active_model = ai.text_model
                ai._recap_key_pool_size = len(getattr(ai, "api_keys", [ai.api_key]))
                ai._recap_model_pool_size = len(getattr(ai, "models", [ai.text_model]))
                ai._recap_model_chain = list(getattr(ai, "models", [ai.text_model]))
                ai._recap_rotate_gemini_key = lambda: False
                ai._recap_advance_gemini_model = lambda reason="": False
                ai._recap_advance_after_key_pool = lambda: False
                ai._recap_back_to_first_model = lambda: None

            self.progress(2, 6, "Story context memory")
            self.log("🧠 [2/6] Gemini Story Context Memory pass...")
            context_source_fp = fp + "|seg:" + segmentation_profile + "|units:" + _timestamp_units_fingerprint(units)
            story_context = build_story_context(
                ai, units,
                batch_max_items=self.story_context_batch_max_items,
                log=self.log,
                should_stop=self.should_stop,
                checkpoint_path=context_checkpoint_file,
                source_fingerprint=context_source_fp,
                reuse=reuse,
            )
            _atomic_json(context_file, {
                "planner_mode": PLANNER_MODE,
                "source_fingerprint": context_source_fp,
                "context": story_context,
            })

            self.progress(3, 6, "YouTube metadata + chapters")
            self.log("🎬 [3/6] AI chapterization + Burmese YouTube upload metadata...")
            publication_metadata = plan_youtube_metadata(
                ai, units, story_context,
                source_title=original_title,
                source_duration=duration,
                opening_mode=effective_opening_mode,
                manual_opening_seconds=self.opening_replace_seconds,
                cache_path=publication_metadata_file,
                source_fingerprint=context_source_fp,
                reuse=reuse,
                log=self.log,
                should_stop=self.should_stop,
            )
            opening_decision = dict(publication_metadata.get("opening_decision") or {})
            source_units = units
            full_source_coverage = assign_full_coverage_boundaries(source_units, duration, source_start_time=0.0)
            video_boundaries_by_id = {
                int(row["id"]): (float(row["video_start"]), float(row["video_end"]))
                for row in full_source_coverage
            }
            valid_unit_ids = {int(unit["id"]) for unit in source_units}
            def _safe_id_list(value: Any) -> list[int]:
                if not isinstance(value, list):
                    return []
                result: set[int] = set()
                for item in value:
                    try:
                        uid = int(item)
                    except (TypeError, ValueError):
                        continue
                    if uid in valid_unit_ids:
                        result.add(uid)
                return sorted(result)

            removed_ids = set(_safe_id_list(opening_decision.get("remove_source_ids")))
            movie_intro_ids = set(_safe_id_list(opening_decision.get("movie_intro_ids"))) - removed_ids
            try:
                cut_id = int(opening_decision.get("cut_through_id")) if opening_decision.get("cut_through_id") is not None else None
            except (TypeError, ValueError):
                cut_id = None
            cut_seconds = max(0.0, float(opening_decision.get("cut_source_seconds") or 0.0)) if cut_id else 0.0
            if effective_opening_mode == "replace" and cut_id is not None and not removed_ids:
                removed_ids = {int(unit["id"]) for unit in source_units if int(unit["id"]) <= cut_id}
            try:
                story_start_id = int(opening_decision.get("story_start_id"))
            except (TypeError, ValueError):
                story_start_id = next((int(unit["id"]) for unit in source_units if int(unit["id"]) not in removed_ids),
                                      int(source_units[0]["id"]))
            if story_start_id not in valid_unit_ids or story_start_id in removed_ids:
                story_start_id = next((int(unit["id"]) for unit in source_units if int(unit["id"]) not in removed_ids),
                                      int(source_units[0]["id"]))
            # Auto deletions are permitted only before the model-identified story boundary.
            if effective_opening_mode == "auto":
                removed_ids = {uid for uid in removed_ids if uid < story_start_id}
                movie_intro_ids = {uid for uid in movie_intro_ids if uid < story_start_id and uid not in removed_ids}
            narration_units = [unit for unit in source_units if int(unit["id"]) not in removed_ids]
            story_units = [unit for unit in narration_units if int(unit["id"]) >= story_start_id]
            if len(story_units) < 3 and (removed_ids or movie_intro_ids):
                self.log("⚠️ Intro decision would leave fewer than three story lines; preserving the full source")
                removed_ids, movie_intro_ids = set(), set()
                narration_units, story_units = source_units, source_units
                story_start_id = int(source_units[0]["id"])
                cut_id, cut_seconds = None, 0.0
                opening_decision["reason"] = "Safe fallback: too little story remained after the proposed intro edit."
            first_retained_unit = narration_units[0] if narration_units else None
            resume_seconds = float(first_retained_unit.get("speech_start", 0.0)) if first_retained_unit else 0.0
            prefix_removed: list[dict[str, Any]] = []
            for unit in source_units:
                if int(unit["id"]) in removed_ids:
                    prefix_removed.append(unit)
                else:
                    break
            natural_pause_seconds = 0.0
            if prefix_removed and first_retained_unit:
                cut_id = int(prefix_removed[-1]["id"])
                cut_seconds = float(prefix_removed[-1].get("speech_end", 0.0))
                natural_pause_seconds = max(0.0, resume_seconds - cut_seconds)
            opening_decision.update({
                "remove_source_ids": sorted(removed_ids),
                "movie_intro_ids": sorted(movie_intro_ids),
                "story_start_id": story_start_id,
                "story_start_source_seconds": round(float(next((unit.get("speech_start", 0.0) for unit in story_units
                                                                  if int(unit["id"]) == story_start_id), 0.0)), 3),
                "cut_through_id": cut_id,
                "cut_source_seconds": round(cut_seconds, 3),
                "resume_source_seconds": round(resume_seconds, 3),
                "natural_pause_seconds": round(natural_pause_seconds, 3),
            })
            publication_metadata["opening_decision"] = opening_decision
            publication_metadata["opening_edit"] = {
                "remove_source_ids": sorted(removed_ids),
                "movie_intro_ids": sorted(movie_intro_ids),
                "story_start_id": story_start_id,
                "confidence": float(opening_decision.get("confidence", 0.0) or 0.0),
                "reason": str(opening_decision.get("reason") or ""),
            }
            story_ids = {int(unit["id"]) for unit in story_units}
            chapter_rows = [dict(ch) for ch in (publication_metadata.get("chapters") or [])
                            if isinstance(ch, dict) and int(ch.get("start_id", -1)) in story_ids]
            if story_units and (not chapter_rows or int(chapter_rows[0].get("start_id", -1)) != int(story_units[0]["id"])):
                chapter_rows.insert(0, {"start_id": int(story_units[0]["id"]), "title": "The First Shadow"})
            publication_metadata["chapters"] = chapter_rows[:8]
            units = narration_units
            _atomic_json(publication_metadata_file, {
                "version": PUBLICATION_METADATA_VERSION,
                "prompt_version": PUBLICATION_METADATA_PROMPT_VERSION,
                "request_fingerprint": publication_metadata.get("request_fingerprint", ""),
                "metadata": publication_metadata,
            })
            if removed_ids:
                self.log(f"🎞️ Source-agnostic intro edit: removed source IDs {sorted(removed_ids)}; "
                         f"kept movie-intro IDs {sorted(movie_intro_ids)}; story starts at ID {story_start_id:05d}")
            else:
                self.log(f"🎞️ No channel promo removed; retain source content from story boundary ID {story_start_id:05d}")

            self.progress(4, 6, "BGM script evaluation")
            self.log("🎼 [4/6] BGM script evaluation — story-only transcript + context, before translation...")
            music_source_fp = context_source_fp + "|story:" + _timestamp_units_fingerprint(story_units)
            bgm_plan = evaluate_bgm_cues(
                ai,
                story_units,
                bgm_catalog,
                cache_path=bgm_checkpoint_file,
                source_fingerprint=music_source_fp,
                story_context=story_context,
                request_json=lambda client, prompt, log=None: _gemini_json(client, prompt, log=log),
                log=self.log,
                should_stop=self.should_stop,
                fatal_errors=(GeminiKeyPoolExhaustedError,),
            )

            self.progress(5, 6, "Timestamp translation")
            self.log(f"🌐 [5/6] Gemini {language_name} → Myanmar translation — narrator source | V2 Smart Sync | no summary / no shortening...")
            batches = _batch_by_size(units, max_items=self.translation_batch_max_items, max_chars=16000)
            translated_all: list[dict[str, Any]] = []
            if reuse and translations_file.is_file():
                try:
                    saved = json.loads(translations_file.read_text(encoding="utf-8"))
                    saved_items = saved.get("items") or []
                    if (saved.get("planner_mode") == PLANNER_MODE and saved.get("source_fingerprint") == fp
                            and str(saved.get("segmentation_profile") or "") == segmentation_profile
                            and isinstance(saved_items, list)):
                        saved_by_id: dict[int, dict[str, Any]] = {}
                        for row in saved_items:
                            if not isinstance(row, dict):
                                continue
                            try:
                                uid = int(row.get("id"))
                            except Exception:
                                continue
                            saved_by_id.setdefault(uid, row)

                        safe_prefix: list[dict[str, Any]] = []
                        bad_id: int | None = None
                        for src in units:
                            uid = int(src["id"])
                            saved_row = saved_by_id.get(uid)
                            if saved_row is None:
                                bad_id = uid
                                break
                            if _clean(saved_row.get("source_text")) != _clean(src.get("source_text")):
                                bad_id = uid
                                break
                            saved_ts = _clean(saved_row.get("timestamp"))
                            if saved_ts and saved_ts != _clean(src.get("timestamp")):
                                bad_id = uid
                                break
                            tr = _sanitize_translation_text(saved_row.get("translation"))
                            tr = _normalize_approved_genre_translation(str(src.get("source_text") or ""), tr, original_title)
                            if not _has_speakable_content(tr):
                                bad_id = uid
                                break
                            clean_saved = dict(saved_row)
                            clean_saved["translation"] = tr
                            if _title_preservation_violations([clean_saved], original_title):
                                bad_id = uid
                                self.log(
                                    f"⚠️ Cached translation changed the original movie title at ID {uid:05d}; "
                                    "retranslating from this batch"
                                )
                                break
                            if _genre_translation_violations([src], [clean_saved], original_title):
                                bad_id = uid
                                self.log(f"⚠️ Cached translation at ID {uid:05d} does not follow the approved genre glossary; "
                                         "retranslating from this batch")
                                break
                            safe_prefix.append(clean_saved)

                        translated_all = safe_prefix
                        ignored_obsolete = max(0, len(saved_items) - len(safe_prefix))
                        if len(safe_prefix) == len(units) and ignored_obsolete:
                            self.log(
                                f"♻️ Translation checkpoint sanitized — reusing all {len(safe_prefix)} valid unit(s); "
                                f"ignoring {ignored_obsolete} removed or obsolete source row(s)"
                            )
                        elif bad_id is not None:
                            self.log(
                                f"⚠️ Translation checkpoint stops before ID {bad_id:05d}; "
                                "resume will regenerate from that batch"
                            )
                        if translated_all:
                            self.log(f"♻️ Timestamp Translation resume — {len(translated_all)}/{len(units)} safe units already done")
                except Exception as exc:
                    self.log(f"⚠️ Translation checkpoint ignored: {exc}")
                    translated_all = []

            unit_index = {int(x["id"]): idx for idx, x in enumerate(units)}
            completed_ids = {int(x["id"]) for x in translated_all}
            for bi, batch in enumerate(batches, 1):
                batch_ids = [int(x["id"]) for x in batch]
                if all(uid in completed_ids for uid in batch_ids):
                    continue
                if any(uid in completed_ids for uid in batch_ids):
                    # Checkpoints are written at complete-batch boundaries; a partial batch is unsafe to reuse.
                    translated_all = [x for x in translated_all if int(x["id"]) < batch_ids[0]]
                    completed_ids = {int(x["id"]) for x in translated_all}
                if self.should_stop():
                    raise InterruptedError("STOP requested during timestamp translation")
                last_index = unit_index[int(batch[-1]["id"])]
                prev = translated_all[-self.context_overlap:] if self.context_overlap else []
                nxt = units[last_index + 1:last_index + 1 + self.lookahead] if self.lookahead else []
                self.log(f"🌐 Translate batch {bi}/{len(batches)} — IDs {batch[0]['id']:05d}–{batch[-1]['id']:05d}")
                try:
                    translated = translate_batch(
                        ai,
                        story_context=story_context,
                        previous_context=prev,
                        current=batch,
                        next_context=nxt,
                        log=self.log,
                        source_language=language_name,
                        original_title=original_title,
                    )
                except GeminiKeyPoolExhaustedError as exc:
                    saved = len(translated_all)
                    remaining = len(units) - saved
                    self.log(f"💾 Translation checkpoint safe — {saved}/{len(units)} units saved; {remaining} remaining")
                    raise GeminiKeyPoolExhaustedError(
                        f"{exc}\n\nSaved progress: {saved}/{len(units)} units; "
                        f"remaining: {remaining}. Resume will start at ID {batch_ids[0]:05d}."
                    ) from exc
                if self.translation_audit:
                    translated = audit_and_repair_batch(
                        ai,
                        translated,
                        story_context=story_context,
                        previous_context=prev,
                        next_context=nxt,
                        log=self.log,
                        original_title=original_title,
                    )
                source_by_id = {int(row["id"]): str(row.get("source_text") or "") for row in batch}
                for row in translated:
                    uid = int(row["id"])
                    row["translation"] = _normalize_approved_genre_translation(
                        source_by_id.get(uid, ""), str(row.get("translation") or ""), original_title,
                    )
                genre_issues = _genre_translation_violations(batch, translated, original_title)
                if genre_issues:
                    raise RuntimeError("Translation audit failed approved genre glossary: " + "; ".join(genre_issues[:8]))
                translated = _drop_foreign_letters(translated, self.log, original_title=original_title)
                for row in translated:
                    checked_translation = _translation_for_script_checks(row, original_title)
                    if _latin_words(checked_translation):
                        self.log(f"⚠️ ID {int(row['id']):05d}: English words kept ({', '.join(_latin_words(checked_translation))}); "
                                 "Edit Text can fix the line")
                for a, b in find_repeated_next_lines(translated, translated_all[-1:]) + find_near_duplicates(translated, translated_all[-2:]):
                    self.log(f"⚠️ IDs {a:05d}/{b:05d} may say the same thing twice; Edit Text can fix the lines")
                translated_all.extend(translated)
                completed_ids.update(int(x["id"]) for x in translated)
                _atomic_json(translations_file, {
                    "planner_mode": PLANNER_MODE,
                    "segmentation_profile": segmentation_profile,
                    "source_fingerprint": fp,
                    "translation_direction": direction,
                    "translation_prompt_version": TRANSLATION_PROMPT_VERSION,
                    "translation_title_guard_version": TITLE_PRESERVATION_VERSION,
                    "completed": len(translated_all),
                    "total": len(units),
                    "items": translated_all,
                })

        if [int(x["id"]) for x in translated_all] != [int(x["id"]) for x in units]:
            raise RuntimeError("Final translation ID sequence mismatch")
        _atomic_json(translations_file, {
            "planner_mode": PLANNER_MODE,
            "segmentation_profile": segmentation_profile,
            "source_fingerprint": fp,
            "translation_direction": direction,
            "translation_prompt_version": TRANSLATION_PROMPT_VERSION,
            "translation_title_guard_version": TITLE_PRESERVATION_VERSION,
            "completed": len(translated_all),
            "total": len(units),
            "items": translated_all,
        })

        self.progress(6, 6, "Build Smart Sync plan")
        self.log("🧩 [6/6] V2 Smart Sync boundaries → story coverage after the opening boundary...")
        plan = make_translation_plan(
            translated_all,
            duration,
            source_title=original_title,
            transcript=transcript,
            story_context=story_context,
            source_start_time=0.0,
            video_boundaries=video_boundaries_by_id,
        )
        plan["standalone_source_path"] = str(source)
        plan["segmentation_profile"] = segmentation_profile
        plan["boundary_profile"] = BOUNDARY_PROFILE
        plan["publication_metadata_version"] = PUBLICATION_METADATA_VERSION
        plan["translation_prompt_version"] = TRANSLATION_PROMPT_VERSION
        plan["opening_mode"] = effective_opening_mode
        plan["opening_replace_seconds"] = round(self.opening_replace_seconds, 2)
        plan["opening"] = {
            "enabled": effective_opening_mode != "off",
            "asset_path": self.opening_asset_path,
            "audio_asset_path": self.opening_audio_path,
            "mode": effective_opening_mode,
            "cut_through_id": cut_id,
            "cut_source_seconds": round(cut_seconds, 3),
            "resume_source_seconds": round(resume_seconds, 3),
            "natural_pause_seconds": round(natural_pause_seconds, 3),
            "scene_duration_seconds": OPENING_DURATION_SECONDS,
            "audio_start_seconds": 0.0,
            "audio_policy": "separate packaged MP3; no generated opening TTS or gain/fade/duck automation; -1 dBFS summed-peak safety limit",
            "ai_bgm_not_before_seconds": 10.0,
            "removed_source_ids": sorted(removed_ids),
            "movie_intro_ids": sorted(movie_intro_ids),
            "story_start_id": story_start_id,
        }
        plan["youtube_metadata"] = {
            "title": publication_metadata.get("title", ""),
            "description_body": publication_metadata.get("description_body", ""),
            "thumbnail_hook": publication_metadata.get("thumbnail_hook", ""),
            "hashtags": list(publication_metadata.get("hashtags") or []),
            "excluded_movie_titles": list(publication_metadata.get("excluded_movie_titles") or []),
            "tags": list(publication_metadata.get("tags") or []),
            "category_id": str(publication_metadata.get("category_id") or "1"),
            "chapters": chapter_rows[:8],
            "opening_decision": opening_decision,
            "opening_edit": dict(publication_metadata.get("opening_edit") or {}),
            "generation_status": publication_metadata.get("generation_status", "ai_generated"),
            "draft_path": str(publication_metadata_file),
        }
        plan["translation_direction"] = direction
        plan["translation_prompt_version"] = TRANSLATION_PROMPT_VERSION
        plan["translation_title_guard_version"] = TITLE_PRESERVATION_VERSION
        plan["original_movie_title"] = original_title
        plan["source_language"] = whisper_language
        plan["target_language"] = "mm"
        plan["translation_batch_count"] = len(batches)
        plan["atomic_unit_count"] = len(translated_all)
        plan["bgm_plan_version"] = BGM_PLAN_VERSION
        plan["bgm_library_fingerprint"] = bgm_library_fingerprint
        plan["bgm_cue_plan"] = {
            "phase": "after_whisper_and_story_context_before_translation",
            "prompt_version": bgm_plan.get("prompt_version", 1),
            "windows": bgm_plan.get("windows", 0),
            "checkpoint_file": str(bgm_checkpoint_file),
        }
        plan["bgm_cues"] = list(bgm_plan.get("cues") or [])
        plan["translation_rules"] = {
            "task": "translate",
            "prompt_version": TRANSLATION_PROMPT_VERSION,
            "approved_genre_glossary": APPROVED_GENRE_GLOSSARY,
            "summarize": False,
            "shorten": False,
            "merge_ids": False,
            "delete_ids": False,
            "reorder_ids": False,
            "natural_expansion_allowed": True,
            "new_plot_invention_allowed": False,
            "natural_boundary_preferred": True,
            "local_time_cap_may_split_long_sentence": True,
            "v2_local_sync_anchors": True,
            "sync_target_seconds": self.atomic_target_duration,
            "sync_max_seconds": self.atomic_max_duration,
            "context_read_only_for_each_id": True,
            "adjacent_duplicate_rejected": True,
            "mandatory_per_id_alignment_audit": bool(self.translation_audit),
            "preserve_original_movie_title": True,
            "timestamp_authority": "local-whisper",
            "boundary_profile": BOUNDARY_PROFILE,
        }
        _atomic_json(plan_file, plan)
        _atomic_json(state_file, {
            "version": 5,
            "planner_mode": PLANNER_MODE,
            "segmentation_profile": segmentation_profile,
            "boundary_profile": BOUNDARY_PROFILE,
            "source_fingerprint": fp,
            "source_path": str(source),
            "translation_direction": direction,
            "translation_prompt_version": TRANSLATION_PROMPT_VERSION,
            "transcript_ready": True,
            "context_ready": True,
            "translation_ready": True,
            "plan_ready": True,
            "publication_metadata_version": PUBLICATION_METADATA_VERSION,
            "opening_mode": effective_opening_mode,
            "opening_replace_seconds": round(self.opening_replace_seconds, 2),
            "atomic_units": len(translated_all),
        })
        self.progress(6, 6, "Plan ready")
        self.log(f"✅ smart_sync_plan.json READY — V2-style local sync units={len(plan['segments'])}")
        return plan_file, plan
