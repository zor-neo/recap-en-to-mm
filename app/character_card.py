"""Character card generation: person frame extraction, background removal, outline + label."""
from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    import mediapipe as mp
    _MP_AVAILABLE = hasattr(mp, "solutions")
except Exception:
    _MP_AVAILABLE = False

_HOG = cv2.HOGDescriptor()
_HOG.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
try:
    from rembg import remove as rembg_remove
    _REMBG_AVAILABLE = True
except Exception:
    _REMBG_AVAILABLE = False


def _font(size: int) -> ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for c in candidates:
        if os.path.isfile(c):
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


def find_person_frame(video_path: Path, target_time: float, window: float = 3.0) -> np.ndarray | None:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps if fps else 0
    lo = max(0.0, target_time - window)
    hi = min(duration if duration > 0 else target_time + window, target_time + window)
    best_frame = None
    best_score = -1.0
    t = lo
    while t <= hi + 1e-6:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
        ok, frame = cap.read()
        if ok and frame is not None:
            score = 0.0
            try:
                rects, weights = _HOG.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.05)
                if len(rects) > 0:
                    areas = [r[2] * r[3] for r in rects]
                    score = max(areas) / float(frame.shape[0] * frame.shape[1]) + 0.1
            except Exception:
                score = 0.05
            if score == 0.0:
                score = 0.01  # keep frame as fallback
            if score > best_score:
                best_score = score
                best_frame = frame.copy()
        t += 0.5
    cap.release()
    if best_frame is None:
        # fallback: exact timestamp
        cap = cv2.VideoCapture(str(video_path))
        cap.set(cv2.CAP_PROP_POS_MSEC, target_time * 1000.0)
        ok, frame = cap.read()
        cap.release()
        if ok:
            best_frame = frame
    return best_frame


def _outline_rgba(rgba: Image.Image, outline_color=(0, 255, 255, 255), thickness: int = 6) -> Image.Image:
    arr = np.array(rgba)
    if arr.shape[2] != 4:
        return rgba
    alpha = arr[:, :, 3]
    kernel = np.ones((thickness * 2 + 1, thickness * 2 + 1), np.uint8)
    dilated = cv2.dilate(alpha, kernel, iterations=1)
    outline_mask = cv2.subtract(dilated, alpha)
    out = np.zeros_like(arr)
    out[:, :, 0] = outline_color[0]
    out[:, :, 1] = outline_color[1]
    out[:, :, 2] = outline_color[2]
    out[:, :, 3] = outline_mask
    outline_img = Image.fromarray(out, mode="RGBA")
    # composite outline behind subject
    base = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    base.alpha_composite(outline_img)
    base.alpha_composite(rgba)
    return base


def make_character_card(video_path: Path, timestamp: float, name: str, label: str, output_path: Path, size=(1920, 1080)) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    frame = find_person_frame(video_path, timestamp)
    if frame is None:
        raise RuntimeError(f"No frame found for {name}")
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb).convert("RGBA")
    # remove background
    if _REMBG_AVAILABLE:
        try:
            pil = rembg_remove(pil)
        except Exception:
            pass
    # resize subject to fit
    canvas_w, canvas_h = size
    subject = pil
    # scale subject to 70% of canvas height
    scale = min((canvas_w * 0.6) / max(1, subject.width), (canvas_h * 0.75) / max(1, subject.height))
    new_w = max(1, int(subject.width * scale))
    new_h = max(1, int(subject.height * scale))
    subject = subject.resize((new_w, new_h), Image.LANCZOS)
    subject = _outline_rgba(subject, outline_color=(0, 255, 255, 255), thickness=8)

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    x = (canvas_w - new_w) // 2
    y = (canvas_h - new_h) // 2
    canvas.alpha_composite(subject, (x, y))

    draw = ImageDraw.Draw(canvas)
    text = f"{name}\n{label}".strip()
    font = _font(max(24, canvas_w // 28))
    # draw text at bottom center with shadow
    bbox = draw.multiline_textbbox((0, 0), text, font=font, align="center")
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = (canvas_w - tw) // 2
    ty = canvas_h - th - canvas_h // 12
    for dx in (-2, 0, 2):
        for dy in (-2, 0, 2):
            draw.multiline_text((tx + dx, ty + dy), text, font=font, fill=(0, 0, 0, 255), align="center")
    draw.multiline_text((tx, ty), text, font=font, fill=(255, 255, 255, 255), align="center")

    canvas.save(output_path, format="PNG")
    return output_path
