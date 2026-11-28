"""Recap narration -> shaped, transparent PNG cues and one sparse FFmpeg image stream.

The subtitle tool's font/outline/shadow/panel controls are retained. Chromium shapes Myanmar text;
cue boundaries are language-aware and independent of visual font-size/width settings.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import re
import unicodedata
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from subtitle_fonts import myanmar_fonts

DEFAULTS = dict(enabled=True, font="Myanmar Text", size=48, bold=False, color="#FFFFFF",
                outline_color="#252525", outline_width=-1, shadow=0, box_enabled=True,
                box_color="#383838", box_opacity=62, width=0.86, position=[0.5, 0.92])
SAMPLE = "ကျွန်တော် အိမ်ပြန်လမ်းမှာ တစ်ယောက်တည်း လမ်းလျှောက်လာခဲ့တယ်။"
MAX_CUE_GRAPHEMES = 36
TARGET_CUE_SECONDS = 3.0
MIN_CUE_SECONDS = 1.4
MIN_PHRASE_GRAPHEMES = 12
MIN_GROUP_GRAPHEMES = 18
_CUE_PUNCTUATION = {"၊", ",", ";", ":", "။", ".", "!", "?", "…"}
_PHRASE_ENDINGS = (
    "ပြီးနောက်", "ပြီးတော့", "သောအခါ", "တဲ့အခါ", "သည့်အခါ", "တဲ့အတွက်",
    "သောကြောင့်", "ဖြစ်ပြီး", "ပြီး", "လျှင်", "ကြောင့်", "အတွက်", "အထိ",
    "လည်း", "တော့", "တယ်", "ခဲ့",
)
_CLAUSE_CONNECTORS = (
    "တစ်ချိန်တည်းမှာ", "အဲဒီအချိန်မှာ", "အဲ့ဒီအချိန်မှာ", "သို့သော်လည်း",
    "အခြားတစ်ဖက်မှာ", "ဒါပေမယ့်", "ဒါပေမဲ့", "သို့ရာတွင်", "သို့သော်",
    "ဒါကြောင့်ပဲ", "ဒါကြောင့်", "ထို့ကြောင့်", "အဲဒီနောက်", "အဲ့ဒီနောက်",
    "နောက်ဆုံးမှာ", "ထို့နောက်", "ပြီးနောက်", "ဒါနဲ့",
)


@lru_cache(maxsize=1)
def _browser_launcher():
    # Load this tool's own renderer by its exact path (another "services" package may be on sys.path).
    path = Path(__file__).resolve().parents[1] / "services" / "text_overlay_service.py"
    spec = spec_from_file_location("recap_text_overlay_service", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._browser_candidates


def style(values: dict | None = None) -> dict:
    s = {**DEFAULTS, **(values or {})}
    s["size"] = max(12, min(144, int(s["size"])))
    s["width"] = max(.2, min(1., float(s["width"])))
    s["outline_width"] = max(-1, min(12, int(s["outline_width"])))
    s["shadow"] = max(0, min(12, int(s["shadow"])))
    s["box_opacity"] = max(0, min(100, int(s["box_opacity"])))
    s["position"] = [max(0., min(1., float(v))) for v in s["position"][:2]]
    if len(s["position"]) != 2:
        s["position"] = list(DEFAULTS["position"])
    for key in ("color", "outline_color", "box_color"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(s[key])):
            raise ValueError(f"Subtitle {key}: #RRGGBB လို ရေးပါ။")
    return s


def scaled(values: dict, k: float) -> dict:
    """The style for a smaller frame (720p / 480p video quality): pixel sizes times k, places and widths as they are,
    so the subtitle looks the same as on the 1080 frame it was set up on."""
    s = style(values)
    if k >= 0.999:
        return s
    return style({**s, "size": max(12, round(s["size"] * k)), "shadow": round(s["shadow"] * k),
                  "outline_width": s["outline_width"] if s["outline_width"] < 0 else round(s["outline_width"] * k)})


def geometry(s: dict, frame: tuple[int, int]) -> tuple[int, int, int, int]:
    fw, fh = frame
    width = max(8, round(fw * s["width"]))
    height = min(fh, math.ceil(s["size"] * 3.4 + 2 * max(s["shadow"], s["outline_width"], 4)))
    x = max(0, min(fw - width, round(fw * s["position"][0] - width / 2)))
    y = max(0, min(fh - height, round(fh * s["position"][1] - height)))
    return width, height, x, y


def _clean(text: str) -> str:
    text = re.sub(r"\s*\([A-Za-z0-9 ,.'\-]+\)", "", str(text))
    return re.sub(r"\s+", " ", text).strip()


def _fmt(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{sec:02},{ms:03}"


def write_srt(cues: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n\n".join(f"{i}\n{_fmt(c['start'])} --> {_fmt(c['end'])}\n{c['text']}"
                                  for i, c in enumerate(cues, 1)) + "\n", encoding="utf-8")
    return path


def upload_srt(final_video: Path, segments: list[dict], burned_srt: str | Path | None = None) -> Path:
    """The SRT for uploading next to a finished video: <video folder>/SRT_for_upload/<video name>.srt — not beside the
    video, where VLC / PotPlayer / MX Player load a same-name .srt and show every line twice (RECAP tool, 2026-10-12).
    Burned subtitles use the same language-aware cards as the picture; otherwise the same semantic chunker builds them."""
    final_video = Path(final_video)
    target = final_video.parent / "SRT_for_upload" / f"{final_video.stem}.srt"
    if burned_srt and Path(burned_srt).is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(Path(burned_srt).read_bytes())
        return target
    return write_srt(timed_caption_segments(segments), target)


def _grapheme_clusters(text: str) -> list[str]:
    """Count Myanmar combining marks and kinzi/virama sequences with their base grapheme."""
    clusters: list[str] = []
    join_next = False
    for char in str(text):
        category = unicodedata.category(char)
        is_extend = category in {"Mn", "Mc", "Me"} or char in {"\u200d", "\ufe0e", "\ufe0f"}
        if clusters and (is_extend or join_next):
            clusters[-1] += char
        else:
            clusters.append(char)
        join_next = char in {"\u1039", "\u200d"}
    return clusters


def _cue_weight(text: str) -> int:
    return sum(not cluster.isspace() for cluster in _grapheme_clusters(text))


def _split_clause_connectors(text: str) -> list[str]:
    for connector in _CLAUSE_CONNECTORS:
        search_from = 1
        while True:
            index = text.find(connector, search_from)
            if index < 0:
                break
            if text[index - 1].isspace():
                left, right = text[:index].strip(), text[index:].strip()
                if _cue_weight(left) >= MIN_PHRASE_GRAPHEMES and _cue_weight(right) >= MIN_PHRASE_GRAPHEMES:
                    return _split_clause_connectors(left) + _split_clause_connectors(right)
            search_from = index + len(connector)
    return [text.strip()] if text.strip() else []


def _semantic_atoms(text: str) -> list[str]:
    atoms: list[str] = []
    current: list[str] = []
    for cluster in _grapheme_clusters(text):
        current.append(cluster)
        if cluster in _CUE_PUNCTUATION:
            atom = "".join(current).strip()
            if atom:
                atoms.append(atom)
            current = []
    tail = "".join(current).strip()
    if tail:
        atoms.append(tail)
    return [part for atom in atoms for part in _split_clause_connectors(atom)]


def _split_long_phrase_at_safe_boundary(phrase: str) -> list[str]:
    """Split an oversized clause at a Burmese phrase/word boundary, never inside a word."""
    pending = phrase.strip()
    pieces: list[str] = []
    while _cue_weight(pending) > MAX_CUE_GRAPHEMES:
        clusters = _grapheme_clusters(pending)
        seen = 0
        candidates: list[tuple[int, int, int]] = []
        for index, cluster in enumerate(clusters):
            if not cluster.isspace():
                seen += 1
                if seen > MAX_CUE_GRAPHEMES:
                    break
                continue
            if seen < MIN_PHRASE_GRAPHEMES:
                continue
            left = "".join(clusters[:index]).strip()
            last_word = left.split()[-1] if left.split() else ""
            preferred = int(any(last_word.endswith(ending) for ending in _PHRASE_ENDINGS))
            candidates.append((preferred, seen, index + 1))
        if not candidates:
            # Keep an indivisible phrase whole; the renderer will shrink its font to fit two lines.
            break
        _, _, cut = max(candidates, key=lambda candidate: (candidate[0], candidate[1]))
        left, pending = "".join(clusters[:cut]).strip(), "".join(clusters[cut:]).strip()
        if not left:
            break
        pieces.append(left)
        if not pending:
            break
    if pending:
        pieces.append(pending)
    return pieces


def _group_phrases(phrases: list[str], group_count: int) -> list[str]:
    """Balance adjacent complete phrase units across cards without cutting any unit."""
    if not phrases:
        return []
    group_count = max(1, min(int(group_count), len(phrases)))
    if group_count == 1:
        return [" ".join(phrase.strip() for phrase in phrases if phrase.strip())]

    groups: list[str] = []
    cursor = 0
    remaining_weight = sum(_cue_weight(phrase) for phrase in phrases)
    for group_index in range(group_count - 1):
        groups_left = group_count - group_index
        target_weight = remaining_weight / groups_left
        last_allowed = len(phrases) - (groups_left - 1)
        current: list[str] = []
        current_weight = 0
        while cursor < last_allowed:
            phrase = phrases[cursor]
            phrase_weight = _cue_weight(phrase)
            if current and current_weight >= target_weight * 0.65 and current_weight + phrase_weight > target_weight:
                break
            current.append(phrase)
            current_weight += phrase_weight
            cursor += 1
            if current_weight >= target_weight:
                break
        if not current and cursor < len(phrases):
            current.append(phrases[cursor])
            current_weight = _cue_weight(phrases[cursor])
            cursor += 1
        groups.append(" ".join(phrase.strip() for phrase in current if phrase.strip()))
        remaining_weight -= current_weight
    groups.append(" ".join(phrase.strip() for phrase in phrases[cursor:] if phrase.strip()))
    return [group for group in groups if group]


def _phrase_level_chunks(text: str, duration_seconds: float | None = None) -> list[str]:
    """Prefer phrase boundaries; combine short phrases and use duration only as a soft grouping hint."""
    atoms = _semantic_atoms(text) or [_clean(text)]
    phrases = [phrase for atom in atoms for phrase in _split_long_phrase_at_safe_boundary(atom)]
    if not phrases:
        return []
    total = sum(_cue_weight(phrase) for phrase in phrases)
    desired = max(1, math.ceil(total / MAX_CUE_GRAPHEMES))
    duration = 0.0
    try:
        duration = max(0.0, float(duration_seconds or 0.0))
    except (TypeError, ValueError):
        pass
    if duration > 0:
        desired = max(desired, math.ceil(duration / TARGET_CUE_SECONDS))
    max_by_text = max(1, total // MIN_GROUP_GRAPHEMES)
    max_by_time = max(1, math.floor(duration / MIN_CUE_SECONDS)) if duration > 0 else desired
    group_count = max(1, min(desired, len(phrases), max_by_text, max_by_time))
    return _group_phrases(phrases, group_count)


def semantic_chunks(text: str, duration_seconds: float | None = None) -> list[str]:
    """Create phrase-level cards with a fixed text budget, independent of font size and timing.

    Three seconds is a soft pacing aim, not a split trigger. Burmese phrase boundaries have priority;
    a long, unbroken phrase remains intact and is fitted visually instead of being cut by characters.
    """
    clean = _clean(text)
    if not clean:
        return []
    # Duration can request more cards only when enough complete phrase units exist to support them.
    return _phrase_level_chunks(clean, duration_seconds=duration_seconds)


def timed_caption_segments(segments: list[dict]) -> list[dict]:
    """Apply the shared semantic chunker and distribute each TTS interval across its cue cards."""
    cues: list[dict] = []
    for segment in segments:
        try:
            start, end = float(segment["start"]), float(segment["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= start:
            continue
        cards = semantic_chunks(segment.get("text", ""), duration_seconds=end - start)
        weights = [max(1, _cue_weight(card)) for card in cards]
        total, elapsed = sum(weights), 0
        for index, (card, weight) in enumerate(zip(cards, weights)):
            cue_start = start + (end - start) * elapsed / total
            elapsed += weight
            cue_end = end if index == len(cards) - 1 else start + (end - start) * elapsed / total
            if cue_end > cue_start:
                cues.append(dict(start=cue_start, end=cue_end, text=card))
    return cues


def write_timeline(cues: list[dict], blank: Path, path: Path, duration: float) -> Path:
    """One PNG packet at each cue/gap boundary, with millisecond timestamps and explicit transparent gaps."""
    lines = ["ffconcat version 1.0"]

    def add(png: Path, seconds: float):
        if seconds <= 0:
            return
        name = png.name.replace("'", "'\\''")
        lines.extend([f"file '{name}'", "option framerate 1000", f"duration {seconds:.6f}"])

    cursor = 0.
    for cue in cues:
        start = max(cursor, min(duration, float(cue["start"])))
        end = min(duration, float(cue["end"]))
        if end <= start:
            continue
        add(blank, start - cursor)
        add(Path(cue["png"]), end - start)
        cursor = end
    add(blank, duration - cursor)
    lines.extend([f"file '{blank.name}'", "option framerate 1000"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class Renderer:
    def __init__(self, values: dict, frame: tuple[int, int], folder: Path):
        self.s, self.frame, self.folder = style(values), frame, folder
        self.width, self.height, self.x, self.y = geometry(self.s, frame)
        self.folder.mkdir(parents=True, exist_ok=True)

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        candidates = _browser_launcher()
        self.pw = sync_playwright().start()
        self.browser = None
        try:
            for _label, launch in candidates(self.pw):
                try:
                    self.browser = launch()
                    break
                except Exception:
                    continue
            if self.browser is None:
                raise RuntimeError("Subtitle PNG ထုတ်ဖို့ Chromium / Chrome / Edge မတွေ့ပါ။")
            self.page = self.browser.new_page(viewport={"width": self.width, "height": self.height},
                                              device_scale_factor=1)
            s = self.s
            font_files = myanmar_fonts().get(s["font"], [])
            font_css = ""
            family = html.escape(s["font"], quote=True)
            if font_files:
                chosen = next((p for p in font_files if ("bold" in p.lower()) == bool(s["bold"])), font_files[0])
                data = base64.b64encode(Path(chosen).read_bytes()).decode()
                font_css = f"@font-face{{font-family:SubtitleFont;src:url(data:font/ttf;base64,{data})}}"
                family = "SubtitleFont"
            stroke = max(2, round(s["size"] * .075)) if s["outline_width"] < 0 else s["outline_width"]
            pad = max(3, math.ceil(s["size"] * .2), stroke + s["shadow"])
            rgb = tuple(int(s["box_color"][i:i+2], 16) for i in (1, 3, 5))
            panel = f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{s['box_opacity']/100})" if s["box_enabled"] else "transparent"
            shadow = f"{s['shadow']}px {s['shadow']}px 1px #000" if s["shadow"] else "none"
            self.page.set_content(f"""<style>{font_css}
html,body{{margin:0;background:transparent;width:100%;height:100%;overflow:hidden}}
#card{{position:absolute;bottom:0;left:0;width:100%;box-sizing:border-box;padding:{pad}px;
background:{panel};text-align:center}}
#text{{font-family:'{family}','Myanmar Text',sans-serif;font-size:{s['size']}px;
font-weight:{700 if s['bold'] else 400};line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere;
color:{s['color']};-webkit-text-stroke:{stroke}px {s['outline_color']};paint-order:stroke fill;
text-shadow:{shadow}}}</style><div id=card><div id=text></div></div>""")
            self.page.evaluate("() => document.fonts.ready")
            self.signature = json.dumps({"style": s, "frame": list(self.frame), "renderer": 3}, sort_keys=True)
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_args):
        if self.browser:
            self.browser.close()
        self.pw.stop()

    def cards(self, text: str, duration_seconds: float = 0.0) -> list[str]:
        """Return language-aware cue chunks; font size affects rendering only, never cut points."""
        return semantic_chunks(text, duration_seconds=duration_seconds)

    def png(self, text: str) -> Path:
        key = hashlib.sha256((self.signature + text).encode()).hexdigest()[:24]
        path = self.folder / f"cue_{key}.png"
        if not path.is_file():
            self.page.evaluate(r"""text => {
const el=document.querySelector('#text');
el.style.removeProperty('font-size');
el.textContent=text;
const lineCount=()=>{
 const range=document.createRange(); range.selectNodeContents(el);
 const tops=[];
 for(const rect of range.getClientRects()) {
  if(rect.width<=0 || rect.height<=0) continue;
  if(!tops.some(top=>Math.abs(top-rect.top)<1.5)) tops.push(rect.top);
 }
 return tops.length;
};
let size=parseFloat(getComputedStyle(el).fontSize), lines=lineCount();
while(lines>2 && size>2) {
 size=Math.max(2,Math.floor(size*.9));
 el.style.fontSize=`${size}px`;
 lines=lineCount();
}
}""", text)
            self.page.locator("#card").evaluate("(el, blank) => {el.style.visibility=blank?'hidden':'visible'}", not text)
            self.page.screenshot(path=str(path), omit_background=True, animations="disabled")
        return path

    def prepare(self, segments: list[dict], *, should_stop=lambda: False, log=print) -> list[dict]:
        timed_cues = timed_caption_segments(segments)
        cues = []
        for index, cue in enumerate(timed_cues):
            if should_stop():
                raise InterruptedError("STOP requested during subtitle PNG rendering")
            cues.append({**cue, "png": str(self.png(cue["text"]))})
            if index % 25 == 0:
                log(f"📝 Subtitle PNG {index+1}/{len(timed_cues)}")
        return cues


def prepare(segments: list[dict], values: dict, frame: tuple[int, int], folder: Path, duration: float,
            *, should_stop=lambda: False, log=print) -> dict:
    with Renderer(values, frame, folder) as renderer:
        cues = renderer.prepare(segments, should_stop=should_stop, log=log)
        blank = renderer.png("")
        timeline = write_timeline(cues, blank, folder / "subtitles.ffconcat", duration)
        srt = write_srt(cues, folder / "narration.srt")
        return dict(timeline=str(timeline), srt=str(srt), x=renderer.x, y=renderer.y, cues=cues)


def sample(values: dict, frame: tuple[int, int], folder: Path) -> Path:
    with Renderer(values, frame, folder) as renderer:
        cards = renderer.cards(SAMPLE)
        return renderer.png(cards[0] if cards else SAMPLE)
