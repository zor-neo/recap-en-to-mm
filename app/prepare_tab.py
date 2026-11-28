from __future__ import annotations

import json
import os
import queue
import re
import shutil
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

from thumbnail_tools import ThumbnailCandidate, extract_thumbnail_candidates, render_gmr_thumbnail
from youtube_metadata import (
    BRAND_SUFFIX,
    format_chapter_timestamp,
    is_generic_fallback_metadata,
    map_chapters_to_timing,
    metadata_to_manifest,
    normalize_hashtags,
    official_title_candidates,
    validate_public_copy_excludes_official_titles,
)


_ORIGINAL_TITLE_DISCLOSURE = re.compile(
    r"^\s*(?:မူရင်းရုပ်ရှင်(?:အမည်|နာမည်)|original\s+(?:movie|film)\s+(?:name|title))\s*[:：].*$",
    re.IGNORECASE,
)
_SRT_TIME_RANGE = re.compile(
    r"(?m)^\s*\d{2}:\d{2}:\d{2}[,.]\d{3}\s+-->\s+\d{2}:\d{2}:\d{2}[,.]\d{3}\s*$"
)
_PUBLISHER_ENV_KEYS = {
    "YOUTUBE_ALLOW_PUBLIC_UPLOADS", "YOUTUBE_ALLOW_SCHEDULED_PUBLICATION", "YOUTUBE_ALLOWED_ROOTS",
    "YOUTUBE_AUTO_UPLOAD_ENABLED", "YOUTUBE_CLIENT_SECRETS_FILE", "YOUTUBE_PUBLISHER_DATA_DIR",
    "YOUTUBE_UPLOAD_LEDGER",
}


def strip_legacy_movie_title_disclosures(description: str) -> tuple[str, int]:
    """Remove legacy lines that explicitly publish the source's movie-title field."""
    kept: list[str] = []
    removed = 0
    for line in str(description or "").splitlines():
        if _ORIGINAL_TITLE_DISCLOSURE.match(line):
            removed += 1
        else:
            kept.append(line)
    return "\n".join(kept).strip(), removed


def has_timed_srt(text: str) -> bool:
    """Return true only when an SRT contains at least one start/end timecode row."""
    return bool(_SRT_TIME_RANGE.search(str(text or "")))


def canonical_burmese_srt_path(video_path: str | Path) -> Path:
    """Return the final narration SRT paired with a rendered Recap video."""
    video = Path(video_path).expanduser().resolve(strict=False)
    return video.parent / "SRT_for_upload" / f"{video.stem}.srt"


def fallback_metadata_detected(metadata: dict[str, Any], draft: dict[str, Any] | None = None) -> bool:
    """Detect known stock/fallback copy, including legacy saved drafts, independent of prior acknowledgment."""
    draft_metadata = (draft.get("metadata") if isinstance(draft, dict) and isinstance(draft.get("metadata"), dict)
                      else draft if isinstance(draft, dict) else {})
    fallback = any(
        source.get("generation_status") == "fallback_review_required" or is_generic_fallback_metadata(source)
        for source in (metadata, draft_metadata)
    )
    return fallback


def legacy_official_title_candidates(metadata: dict[str, Any], draft: dict[str, Any], plan: dict[str, Any]) -> list[str]:
    """Recover official-title guards from old drafts without confusing a platform title for a film title."""
    draft_metadata = draft.get("metadata") if isinstance(draft.get("metadata"), dict) else draft
    found: list[str] = []
    for source in (metadata, draft_metadata):
        for title in official_title_candidates(source):
            if title.casefold() not in {item.casefold() for item in found}:
                found.append(title)
    if found:
        return found

    context = plan.get("story_context") if isinstance(plan.get("story_context"), dict) else {}
    terms = context.get("terms") or []
    names = context.get("name_consistency") or []
    title_text = str(draft_metadata.get("title") or "").casefold()
    tags = draft_metadata.get("tags") or []
    tag_set = {re.sub(r"\s+", " ", str(tag)).strip().casefold() for tag in tags}
    known_names = {str(item).strip().casefold() for item in names if str(item).strip()}
    for item in terms:
        candidate = re.sub(r"\s+", " ", str(item or "")).strip()
        folded = candidate.casefold()
        if (len(candidate) >= 5 and folded in known_names and folded in tag_set and folded in title_text
                and folded not in {value.casefold() for value in found}):
            found.append(candidate)
    return found


def expand_saved_chapters_for_render(metadata: dict[str, Any], render_plan: dict[str, Any]) -> bool:
    """Densify old Prepare metadata from exact final audio timings, preserving existing edited chapter names."""
    chapters = list(metadata.get("chapters") or [])
    timing = render_plan.get("tts_timing_segments")
    if not chapters or not isinstance(timing, list) or not timing:
        return False
    expanded, _events = map_chapters_to_timing(chapters, timing, edited_chapters=chapters)
    if len(expanded) <= len(chapters):
        return False
    metadata["chapters"] = expanded
    return True


class PrepareTab(ttk.Frame):
    """Human review and publishing-preparation surface, separate from Recap rendering."""

    def __init__(
        self,
        master,
        *,
        jobs_dir: str | Path,
        repository_root: str | Path,
        tool: Callable[[str], str],
        environment_path: Callable[[], str] | None = None,
        font_path: str = r"C:\Windows\Fonts\mmrtext.ttf",
        is_busy: Callable[[], bool] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.jobs_dir = Path(jobs_dir)
        self.repository_root = Path(repository_root)
        self.tool = tool
        self.environment_path = environment_path or (lambda: "")
        self.font_path = font_path
        self.is_busy = is_busy or (lambda: False)
        self.on_log = on_log or (lambda _text: None)
        self.job_by_label: dict[str, Path] = {}
        self.job_dir: Path | None = None
        self.metadata: dict[str, Any] = {}
        self.manifest: dict[str, Any] = {}
        self.source_video: Path | None = None
        self.candidates: list[ThumbnailCandidate] = []
        self.selected_candidate: ThumbnailCandidate | None = None
        self._chapter_density_migrated = False
        self._live_preview_enabled = False
        self._live_preview_after_id: str | None = None
        self._candidate_photos: list[tk.PhotoImage] = []
        self._thumbnail_photo: tk.PhotoImage | None = None
        self._task_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._task_busy = False
        self._pending_upload_manifest: Path | None = None
        self.video_id_var = tk.StringVar(value="")
        self.caption_path_var = tk.StringVar(value="")
        self.caption_language_var = tk.StringVar(value="my")
        self.caption_name_var = tk.StringVar(value="Burmese captions")
        self.playlist_id_var = tk.StringVar(value="")

        self.job_choice = tk.StringVar(value="")
        self.source_video_var = tk.StringVar(value="")
        self.title_var = tk.StringVar(value="")
        self.english_title_var = tk.StringVar(value="")
        self.hook_var = tk.StringVar(value="")
        self.hashtags_var = tk.StringVar(value="")
        self.tags_var = tk.StringVar(value="")
        self.thumbnail_path_var = tk.StringVar(value="")
        self.chapter_title_var = tk.StringVar(value="")
        self.privacy_var = tk.StringVar(value="private")
        self.made_for_kids_var = tk.StringVar(value="Not reviewed")
        self.synthetic_var = tk.StringVar(value="Not reviewed")
        self.notify_var = tk.BooleanVar(value=False)
        self.rights_reviewed_var = tk.BooleanVar(value=False)
        self.ai_reviewed_var = tk.BooleanVar(value=False)
        self.fallback_review_var = tk.BooleanVar(value=False)
        self.fallback_review_required = False
        self.status_var = tk.StringVar(value="Choose a completed render to begin human review.")

        self._build()
        self._hook_trace_id = self.hook_var.trace_add("write", self._on_thumbnail_hook_changed)
        self.refresh_jobs(load_selected=False)

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._page_canvas = tk.Canvas(
            self, highlightthickness=0, borderwidth=0,
            background=ttk.Style(self).lookup("TFrame", "background") or "#111318",
        )
        self._page_canvas.grid(row=0, column=0, sticky="nsew")
        self._page_vscroll = ttk.Scrollbar(self, orient="vertical", command=self._page_canvas.yview)
        self._page_vscroll.grid(row=0, column=1, sticky="ns")
        self._page_hscroll = ttk.Scrollbar(self, orient="horizontal", command=self._page_canvas.xview)
        self._page_hscroll.grid(row=1, column=0, sticky="ew")
        self._page_canvas.configure(
            yscrollcommand=self._page_vscroll.set, xscrollcommand=self._page_hscroll.set,
        )
        self._page_content = ttk.Frame(self._page_canvas)
        self._page_window = self._page_canvas.create_window((0, 0), window=self._page_content, anchor="nw")
        self._page_content.bind("<Configure>", self._on_page_content_configure)
        self._page_canvas.bind("<Configure>", self._on_page_canvas_configure)
        self._page_content.columnconfigure(0, weight=1)
        self._page_content.rowconfigure(2, weight=1)

        header = ttk.Frame(self._page_content, padding=(14, 10, 14, 6))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Prepare for YouTube", font=("Segoe UI Semibold", 16)).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="Burmese is sent as the metadata language. The documented API cannot set YouTube Studio’s separate spoken-audio language field. Review the optional English localization for diaspora discovery; nothing uploads until you choose Upload and confirm.",
            style="Muted.TLabel",
            wraplength=920,
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        job_bar = ttk.Frame(self._page_content, padding=(14, 4, 14, 8))
        job_bar.grid(row=1, column=0, sticky="ew")
        job_bar.columnconfigure(1, weight=1)
        ttk.Label(job_bar, text="Completed video").grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.job_combo = ttk.Combobox(job_bar, textvariable=self.job_choice, state="readonly")
        self.job_combo.grid(row=0, column=1, sticky="ew")
        self.job_combo.bind("<<ComboboxSelected>>", lambda _event: self._load_selected_job())
        ttk.Button(job_bar, text="Refresh jobs", command=self.refresh_jobs).grid(row=0, column=2, padx=(7, 0))
        ttk.Button(job_bar, text="Find original video…", command=self._browse_source).grid(row=0, column=3, padx=(7, 0))
        ttk.Button(job_bar, text="Publisher Setup…", command=self._check_publisher_setup).grid(
            row=0, column=4, padx=(7, 0))

        body = ttk.PanedWindow(self._page_content, orient="horizontal")
        body.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 8))
        left = ttk.Frame(body, padding=5)
        right = ttk.Frame(body, padding=8)
        body.add(left, weight=1)
        body.add(right, weight=2)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        ttk.Label(left, text="Original-video frame candidates", font=("Segoe UI Semibold", 11)).grid(
            row=0, column=0, sticky="w")
        ttk.Label(left, text="Five quality-ranked frames, shown at 130% zoom. Untouched originals and zoomed PNGs are saved for PC editing.",
                  style="Muted.TLabel", wraplength=460).grid(row=1, column=0, sticky="w", pady=(2, 7))
        self.candidate_grid = ttk.Frame(left)
        self.candidate_grid.grid(row=2, column=0, sticky="nsew")
        for column in range(3):
            self.candidate_grid.columnconfigure(column, weight=1)
        for row in range(2):
            self.candidate_grid.rowconfigure(row, weight=1)
        for index in range(5):
            self._make_candidate_slot(index)
        candidate_actions = ttk.Frame(left)
        candidate_actions.grid(row=3, column=0, sticky="ew", pady=(6, 4))
        candidate_actions.columnconfigure(0, weight=1)
        candidate_actions.columnconfigure(1, weight=1)
        ttk.Button(candidate_actions, text="Scan five frames", command=lambda: self._scan_candidates(force=True)).grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=2)
        ttk.Button(candidate_actions, text="Open frames folder", command=self._open_candidate_folder).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=2)
        ttk.Button(candidate_actions, text="Export selected photo…", command=self._export_selected_frame).grid(
            row=1, column=0, sticky="ew", padx=(0, 4), pady=2)
        ttk.Button(candidate_actions, text="Choose my thumbnail…", command=self._browse_thumbnail).grid(
            row=1, column=1, sticky="ew", padx=(4, 0), pady=2)
        ttk.Button(candidate_actions, text="Generate GMR thumbnail from selected frame", command=self._generate_thumbnail).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(3, 0))

        thumb_box = ttk.LabelFrame(left, text="Selected thumbnail preview", padding=6)
        thumb_box.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        thumb_box.columnconfigure(0, weight=1)
        self.thumbnail_preview = ttk.Label(thumb_box, text="Generate a thumbnail or choose your own image.", anchor="center")
        self.thumbnail_preview.grid(row=0, column=0, sticky="ew")
        ttk.Label(thumb_box,
                  text="Edit Thumbnail hook; this preview refreshes shortly after typing. Select a frame first. Preview or Upload also generates the thumbnail automatically.",
                  style="Muted.TLabel", wraplength=440).grid(row=1, column=0, sticky="ew", pady=(3, 0))
        ttk.Label(thumb_box, textvariable=self.thumbnail_path_var, style="Muted.TLabel", wraplength=440).grid(
            row=2, column=0, sticky="w", pady=(3, 0))

        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        ttk.Label(right, text="Public title (GMR suffix is added automatically)").grid(row=0, column=0, sticky="w")
        self.title_entry = ttk.Entry(right, textvariable=self.title_var)
        self.title_entry.grid(row=1, column=0, sticky="ew", pady=(3, 7))
        ttk.Label(right, text="Description — official film name is not allowed").grid(row=2, column=0, sticky="nw")
        self.description = tk.Text(right, height=6, wrap="word", undo=True)
        self.description.grid(row=3, column=0, sticky="nsew", pady=(3, 7))

        english_box = ttk.LabelFrame(right, text="Optional English localization — review before upload", padding=5)
        english_box.grid(row=4, column=0, sticky="ew", pady=(0, 7))
        english_box.columnconfigure(0, weight=1)
        ttk.Label(english_box, text="English title (GMR suffix is added automatically)").grid(row=0, column=0, sticky="w")
        ttk.Entry(english_box, textvariable=self.english_title_var).grid(row=1, column=0, sticky="ew", pady=(2, 5))
        ttk.Label(english_box, text="English description — state that narration is in Burmese; no official film name").grid(
            row=2, column=0, sticky="w")
        self.english_description = tk.Text(english_box, height=4, wrap="word", undo=True)
        self.english_description.grid(row=3, column=0, sticky="ew", pady=(2, 2))

        fields = ttk.Frame(right)
        fields.grid(row=5, column=0, sticky="ew")
        fields.columnconfigure(1, weight=1)
        ttk.Label(fields, text="Hashtags (up to 3)").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(fields, textvariable=self.hashtags_var).grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(fields, text="Thumbnail hook").grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(fields, textvariable=self.hook_var).grid(row=1, column=1, sticky="ew", pady=2)
        ttk.Label(fields, text="Search tags").grid(row=2, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(fields, textvariable=self.tags_var).grid(row=2, column=1, sticky="ew", pady=2)
        ttk.Label(fields, text="Channel logo (optional)").grid(row=3, column=0, sticky="w", padx=(0, 8))
        self.logo_path_var = tk.StringVar(value="")
        logo_row = ttk.Frame(fields)
        logo_row.grid(row=3, column=1, sticky="ew")
        logo_row.columnconfigure(0, weight=1)
        ttk.Entry(logo_row, textvariable=self.logo_path_var).grid(row=0, column=0, sticky="ew", pady=2)
        ttk.Button(logo_row, text="Browse…", command=self._browse_logo).grid(row=0, column=1, padx=(6, 0))
        chapter_box = ttk.LabelFrame(right, text="Timestamp chapters", padding=5)
        chapter_box.grid(row=6, column=0, sticky="ew", pady=(2, 7))
        chapter_box.columnconfigure(0, weight=1)
        chapter_box.rowconfigure(0, weight=1)
        chapter_style = ttk.Style(self)
        chapter_style.configure(
            "Prepare.Treeview", background="#141923", fieldbackground="#141923",
            foreground="#f2f5fa", rowheight=25,
        )
        chapter_style.configure(
            "Prepare.Treeview.Heading", background="#283242", foreground="#f7f9fc",
            font=("Segoe UI Semibold", 9),
        )
        chapter_style.map(
            "Prepare.Treeview", background=[("selected", "#385578")],
            foreground=[("selected", "#ffffff")],
        )
        self.chapter_tree = ttk.Treeview(
            chapter_box, columns=("time", "title", "id"), show="headings", height=7,
            style="Prepare.Treeview",
        )
        self.chapter_tree.tag_configure("chapter_even", background="#141923", foreground="#f2f5fa")
        self.chapter_tree.tag_configure("chapter_odd", background="#1b2230", foreground="#f2f5fa")
        self.chapter_tree.heading("time", text="Time")
        self.chapter_tree.heading("title", text="Chapter title (editable)")
        self.chapter_tree.heading("id", text="")
        self.chapter_tree.column("time", width=90, stretch=False)
        self.chapter_tree.column("title", width=330, stretch=True)
        self.chapter_tree.column("id", width=1, stretch=False)
        self.chapter_tree.grid(row=0, column=0, sticky="ew")
        scroll = ttk.Scrollbar(chapter_box, orient="vertical", command=self.chapter_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.chapter_tree.configure(yscrollcommand=scroll.set)
        self.chapter_tree.bind("<<TreeviewSelect>>", self._select_chapter)
        edit_chapter = ttk.Frame(chapter_box)
        edit_chapter.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        edit_chapter.columnconfigure(0, weight=1)
        ttk.Entry(edit_chapter, textvariable=self.chapter_title_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(edit_chapter, text="Update selected title", command=self._update_chapter).grid(row=0, column=1, padx=(6, 0))
        ttk.Label(chapter_box, text="Times are mapped from the final narration. Edit the short chapter titles here.",
                  style="Muted.TLabel").grid(row=2, column=0, columnspan=2, sticky="w", pady=(3, 0))

        caption_box = ttk.LabelFrame(right, text="Timed Burmese SRT — included in the same confirmed push", padding=5)
        caption_box.grid(row=7, column=0, sticky="ew", pady=(0, 7))
        caption_box.columnconfigure(1, weight=1)
        ttk.Label(caption_box, text="Final narration SRT").grid(row=0, column=0, sticky="w", padx=(0, 7))
        ttk.Entry(caption_box, textvariable=self.caption_path_var, state="readonly").grid(row=0, column=1, sticky="ew")
        ttk.Button(caption_box, text="Open / review", command=self._open_caption_file).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(caption_box, text="Track language: Burmese (my)").grid(row=1, column=0, sticky="w", pady=(5, 0))
        ttk.Label(caption_box, text="Track name").grid(row=1, column=1, sticky="e", padx=(6, 5), pady=(5, 0))
        ttk.Entry(caption_box, textvariable=self.caption_name_var, width=24).grid(row=1, column=2, sticky="ew", pady=(5, 0))
        ttk.Label(
            caption_box,
            text="Automatically uses the final video's matching SRT under SRT_for_upload. Review it before upload; caption-only retries do not resend the video.",
            style="Muted.TLabel", wraplength=760,
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

        review = ttk.LabelFrame(right, text="Upload review choices", padding=6)
        review.grid(row=8, column=0, sticky="ew")
        review.columnconfigure(1, weight=1)
        ttk.Label(review, text="Privacy").grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Combobox(review, textvariable=self.privacy_var, values=("private", "unlisted", "public"),
                     state="readonly", width=12).grid(row=0, column=1, sticky="w")
        ttk.Label(review, text="Made for kids").grid(row=0, column=2, sticky="w", padx=(14, 6))
        ttk.Combobox(review, textvariable=self.made_for_kids_var,
                     values=("Not reviewed", "Yes", "No"), state="readonly", width=14).grid(row=0, column=3, sticky="w")
        ttk.Label(review, text="Contains synthetic/altered media").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(5, 0))
        ttk.Combobox(review, textvariable=self.synthetic_var,
                     values=("Not reviewed", "Yes", "No"), state="readonly", width=14).grid(row=1, column=1, sticky="w", pady=(5, 0))
        ttk.Checkbutton(review, text="I reviewed rights/copyright", variable=self.rights_reviewed_var).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(review, text="I reviewed AI disclosure", variable=self.ai_reviewed_var).grid(
            row=2, column=2, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(review, text="Notify subscribers", variable=self.notify_var).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        footer = ttk.Frame(self._page_content, padding=(14, 2, 14, 10))
        footer.grid(row=3, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel", wraplength=700).grid(
            row=0, column=0, sticky="w")
        self.fallback_notice = ttk.Label(
            footer,
            text=("Story-specific metadata generation failed or stock fallback copy was found. Replace the generic "
                  "title/description and review every chapter, or explicitly acknowledge it below before saving or previewing."),
            style="Warning.TLabel", wraplength=900,
        )
        self.fallback_review_check = ttk.Checkbutton(
            footer, text="I reviewed this fallback metadata and accept it for this video",
            variable=self.fallback_review_var,
        )
        self.fallback_notice.grid(row=1, column=0, columnspan=5, sticky="w", pady=(5, 0))
        self.fallback_review_check.grid(row=2, column=0, columnspan=5, sticky="w")
        self.fallback_notice.grid_remove()
        self.fallback_review_check.grid_remove()
        ttk.Button(footer, text="Save Prepare Draft", command=self._save_draft).grid(row=0, column=1, padx=(5, 0))
        ttk.Button(footer, text="Prepare & Preview", command=self._preview_mcp).grid(row=0, column=2, padx=(5, 0))
        ttk.Button(footer, text="Publisher tools…", command=self._open_publisher_tools).grid(
            row=0, column=3, padx=(5, 0))
        ttk.Button(footer, text="Upload…", command=self._upload_mcp).grid(row=0, column=4, padx=(5, 0))

    def _on_page_content_configure(self, _event=None) -> None:
        self._page_canvas.configure(scrollregion=self._page_canvas.bbox("all"))

    def _on_page_canvas_configure(self, event) -> None:
        requested_width = self._page_content.winfo_reqwidth()
        self._page_canvas.itemconfigure(self._page_window, width=max(int(event.width), requested_width))
        self._page_canvas.configure(scrollregion=self._page_canvas.bbox("all"))

    def _make_candidate_slot(self, index: int) -> None:
        frame = ttk.Frame(self.candidate_grid, padding=3, relief="groove")
        frame.grid(row=index // 3, column=index % 3, sticky="nsew", padx=3, pady=3)
        frame.columnconfigure(0, weight=1)
        image_label = ttk.Label(frame, text="No frame", anchor="center", width=18)
        image_label.grid(row=0, column=0, sticky="ew")
        text_label = ttk.Label(frame, text=f"Candidate {index + 1}", anchor="center")
        text_label.grid(row=1, column=0, sticky="ew")
        button = ttk.Button(frame, text="Select", command=lambda i=index: self._select_candidate(i))
        button.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        self.candidate_grid.grid_columnconfigure(index % 3, weight=1)
        setattr(self, f"candidate_image_{index}", image_label)
        setattr(self, f"candidate_text_{index}", text_label)
        setattr(self, f"candidate_button_{index}", button)

    def refresh_jobs(self, *, load_selected: bool = True) -> None:
        current = self.job_choice.get()
        rows: list[tuple[str, Path]] = []
        if self.jobs_dir.is_dir():
            for job in self.jobs_dir.iterdir():
                metadata_path = job / "youtube_metadata.json"
                if not job.is_dir() or not metadata_path.is_file():
                    continue
                try:
                    data = json.loads(metadata_path.read_text(encoding="utf-8"))
                    video = self._video_path(job, data)
                    if video is not None and video.is_file():
                        public_title = str(data.get("title") or job.name).replace(BRAND_SUFFIX, "").strip()
                        rows.append((f"{job.name}  —  {public_title[:60]}", job))
                except Exception:
                    continue
        rows.sort(key=lambda item: item[1].stat().st_mtime_ns, reverse=True)
        self.job_by_label = {label: path for label, path in rows}
        values = list(self.job_by_label)
        self.job_combo.configure(values=values)
        if current in self.job_by_label:
            self.job_choice.set(current)
            if load_selected and self.job_dir != self.job_by_label[current]:
                self._load_selected_job()
        elif values:
            self.job_choice.set(values[0])
            if load_selected:
                self._load_selected_job()
        else:
            self.job_choice.set("")
            self.job_dir = None
            self.status_var.set("No completed job with a final video and metadata was found.")

    def _video_path(self, job: Path, data: dict[str, Any] | None = None) -> Path | None:
        candidates = [
            job / "edge_tts_smart_sync" / "final_edge_tts_smart_sync.mp4",
            Path(str((data or {}).get("final_video_path") or "")),
        ]
        for path in candidates:
            if str(path) not in {"", "."} and path.is_file():
                return path.resolve()
        return None

    def _discover_caption_path(
        self, job: Path, data: dict[str, Any], manifest: dict[str, Any],
    ) -> str:
        """Return only the SRT canonically paired with this job's final video."""
        video = self._video_path(job, data)
        if video is None:
            return ""
        canonical = canonical_burmese_srt_path(video)
        return str(canonical.resolve()) if canonical.is_file() else ""

    def _source_for_job(self, job: Path) -> Path | None:
        for name in ("smart_sync_plan.json", "_planner_worker.json", "_render_worker.json"):
            path = job / name
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for key in ("standalone_source_path", "source_path", "source_video"):
                value = data.get(key)
                if value and Path(str(value)).is_file():
                    return Path(str(value)).resolve()
        return None

    def _story_start_for_job(self, job: Path) -> float:
        try:
            plan = json.loads((job / "smart_sync_plan.json").read_text(encoding="utf-8"))
            opening = plan.get("opening") or {}
            for key in ("resume_source_seconds", "source_resume_seconds", "cut_source_seconds"):
                value = opening.get(key)
                if value is not None:
                    return max(0.0, float(value))
            decision = plan.get("opening_decision") or {}
            value = decision.get("resume_source_seconds") or decision.get("cut_source_seconds")
            if value is not None:
                return max(0.0, float(value))
        except Exception:
            pass
        return 0.0

    def _load_selected_job(self) -> None:
        job = self.job_by_label.get(self.job_choice.get())
        if job is None:
            return
        if self.is_busy():
            messagebox.showinfo("Prepare", "Wait for the current render to finish before reviewing its upload draft.", parent=self)
            return
        self._live_preview_enabled = False
        self.selected_candidate = None
        if self._live_preview_after_id is not None:
            try:
                self.after_cancel(self._live_preview_after_id)
            except Exception:
                pass
            self._live_preview_after_id = None
        try:
            data = json.loads((job / "youtube_metadata.json").read_text(encoding="utf-8"))
            manifest_path = job / "youtube_upload_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        except Exception as exc:
            messagebox.showerror("Prepare", f"Could not load this job's metadata.\n\n{exc}", parent=self)
            return
        try:
            publish_result = json.loads((job / "youtube_publish_result.json").read_text(encoding="utf-8"))
        except Exception:
            publish_result = {}
        plan: dict[str, Any] = {}
        draft: dict[str, Any] = {}
        try:
            plan = json.loads((job / "smart_sync_plan.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        try:
            draft = json.loads((job / "youtube_metadata_draft.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        self.fallback_review_required = fallback_metadata_detected(data, draft)
        self.fallback_review_var.set(data.get("fallback_review_acknowledged") is True)
        if self.fallback_review_required or data.get("fallback_review_acknowledged") is True:
            self.fallback_notice.grid()
            self.fallback_review_check.grid()
        else:
            self.fallback_notice.grid_remove()
            self.fallback_review_check.grid_remove()
        render_plan: dict[str, Any] = {}
        render_plan_paths = [job / "edge_tts_smart_sync" / "smart_sync_plan_edge_tts.json"]
        final_video_value = data.get("final_video_path") or manifest.get("video_path")
        if final_video_value:
            render_plan_paths.insert(0, Path(str(final_video_value)).parent / "smart_sync_plan_edge_tts.json")
        for render_plan_path in dict.fromkeys(render_plan_paths):
            try:
                render_plan = json.loads(render_plan_path.read_text(encoding="utf-8"))
                if isinstance(render_plan.get("tts_timing_segments"), list):
                    break
                render_plan = {}
            except Exception:
                continue
        existing_chapter_count = len(data.get("chapters") or [])
        if expand_saved_chapters_for_render(data, render_plan):
            self.on_log(f"Expanded the saved chapter links from {existing_chapter_count} to {len(data['chapters'])} using final narration timings.")
        rendered_chapters = render_plan.get("youtube_chapters") if isinstance(render_plan.get("youtube_chapters"), list) else []
        self._chapter_density_migrated = bool(rendered_chapters) and len(data.get("chapters") or []) > len(rendered_chapters)
        data["excluded_movie_titles"] = legacy_official_title_candidates(data, draft, plan)
        body = str(data.get("description_body") or data.get("description") or "")
        body, removed_disclosures = strip_legacy_movie_title_disclosures(body)
        if removed_disclosures:
            data["description_body"] = body
            self.on_log("Removed a legacy public ‘original movie name’ line from the Prepare description.")
        self.job_dir = job
        self.metadata = data
        self.manifest = manifest
        self.video_id_var.set(str(publish_result.get("video_id") or ""))
        self.source_video = self._source_for_job(job)
        self.source_video_var.set(str(self.source_video or ""))
        title = str(data.get("title") or "").strip()
        if title.endswith(BRAND_SUFFIX):
            title = title[:-len(BRAND_SUFFIX)].rstrip()
        self.title_var.set(title)
        self.hook_var.set(str(data.get("thumbnail_hook") or title))
        self.hashtags_var.set(" ".join(normalize_hashtags(data.get("hashtags") or ["#မြန်မာဇာတ်လမ်း", "#ရုပ်ရှင်ဇာတ်လမ်း", "#GMR"])))
        self.tags_var.set(", ".join(str(x) for x in data.get("tags", []) if str(x).strip()))
        self.description.delete("1.0", "end")
        self.description.insert("1.0", body)
        localizations = data.get("localizations") if isinstance(data.get("localizations"), dict) else {}
        english = localizations.get("en") if isinstance(localizations.get("en"), dict) else {}
        english_title = str(english.get("title") or "").strip()
        if english_title.endswith(BRAND_SUFFIX):
            english_title = english_title[:-len(BRAND_SUFFIX)].rstrip()
        self.english_title_var.set(english_title)
        self.english_description.delete("1.0", "end")
        self.english_description.insert(
            "1.0", str(english.get("description_body") or english.get("description") or ""))
        self._fill_chapters(data.get("chapters") or [])
        review = dict(data.get("review_fields") or manifest)
        caption_path = self._discover_caption_path(job, data, manifest)
        self.caption_path_var.set(caption_path)
        self.caption_language_var.set("my")
        self.caption_name_var.set(str(review.get("caption_name") or manifest.get("caption_name") or "Burmese captions"))
        self.playlist_id_var.set(str(review.get("playlist_id") or manifest.get("playlist_id") or ""))
        self.privacy_var.set(str(review.get("privacy_status") or "private"))
        self.made_for_kids_var.set(self._review_choice(review.get("made_for_kids")))
        self.synthetic_var.set(self._review_choice(review.get("contains_synthetic_media")))
        self.notify_var.set(bool(review.get("notify_subscribers", False)))
        self.rights_reviewed_var.set(bool(review.get("rights_reviewed", False)))
        self.ai_reviewed_var.set(bool(review.get("ai_disclosure_reviewed", False)))
        thumbnail = str(data.get("thumbnail_path") or review.get("thumbnail_path") or "")
        self.thumbnail_path_var.set(thumbnail)
        self.logo_path_var.set(str(data.get("thumbnail_logo_path") or ""))
        self._show_thumbnail(Path(thumbnail) if thumbnail and Path(thumbnail).is_file() else None)
        self.selected_candidate = None
        self.candidates = []
        self._clear_candidates()
        if self.source_video is not None:
            self._scan_candidates(force=False)
        else:
            self.status_var.set("Original video was not found. Use ‘Find original video…’ to select it.")
        self.on_log(f"📋 Prepare tab loaded job {job.name}")

    @staticmethod
    def _review_choice(value: Any) -> str:
        if value is True:
            return "Yes"
        if value is False:
            return "No"
        return "Not reviewed"

    def _fill_chapters(self, chapters: list[dict[str, Any]]) -> None:
        self.chapter_tree.delete(*self.chapter_tree.get_children())
        for index, row in enumerate(chapters):
            try:
                seconds = float(row.get("start_seconds", row.get("start", 0.0)))
                timestamp = str(row.get("timestamp") or format_chapter_timestamp(seconds))
            except (TypeError, ValueError):
                timestamp = str(row.get("timestamp") or "00:00")
            tag = "chapter_even" if index % 2 == 0 else "chapter_odd"
            self.chapter_tree.insert(
                "", "end", values=(timestamp, str(row.get("title") or ""), str(row.get("start_id", ""))),
                tags=(tag,),
            )

    def _clear_candidates(self) -> None:
        self._candidate_photos.clear()
        for index in range(5):
            getattr(self, f"candidate_image_{index}").configure(image="", text="No frame")
            getattr(self, f"candidate_text_{index}").configure(text=f"Candidate {index + 1}")
            getattr(self, f"candidate_button_{index}").configure(state="disabled")

    def _scan_candidates(self, *, force: bool) -> None:
        if self._task_busy:
            return
        source = Path(self.source_video_var.get().strip())
        if not source.is_file() or self.job_dir is None:
            self.status_var.set("Choose a valid original video before scanning frames.")
            return
        self.source_video = source.resolve()
        self._live_preview_enabled = False
        self.selected_candidate = None
        out_dir = self.job_dir / "prepare" / "thumbnail_candidates"
        story_start = self._story_start_for_job(self.job_dir)
        ffprobe = self.tool("ffprobe")
        self._start_task(
            "Scanning original-video scenes…",
            lambda: extract_thumbnail_candidates(ffprobe, source, out_dir, story_start_seconds=story_start,
                                                 count=5, force=force),
            self._candidates_ready,
        )

    def _candidates_ready(self, candidates: list[ThumbnailCandidate]) -> None:
        self.candidates = list(candidates)
        self.selected_candidate = None
        self._live_preview_enabled = False
        self._candidate_photos.clear()
        self._clear_candidates()
        for index, candidate in enumerate(self.candidates[:5]):
            try:
                photo = tk.PhotoImage(file=candidate.preview_path)
                factor = max(1, photo.width() // 150)
                if factor > 1:
                    photo = photo.subsample(factor, factor)
                self._candidate_photos.append(photo)
                getattr(self, f"candidate_image_{index}").configure(image=photo, text="")
                getattr(self, f"candidate_text_{index}").configure(
                    text=f"{candidate.timestamp:.1f}s · {candidate.score:.0f}/100 · 130%")
                getattr(self, f"candidate_button_{index}").configure(state="normal")
            except Exception as exc:
                getattr(self, f"candidate_text_{index}").configure(text=f"Preview error: {exc}")
        self.status_var.set("130%-zoomed PNGs and untouched source frames are saved in this job's prepare/thumbnail_candidates folder.")

    def _select_candidate(self, index: int) -> None:
        if 0 <= index < len(self.candidates):
            self.selected_candidate = self.candidates[index]
            if (self.metadata.get("thumbnail_source") == "generated_from_original_frame"
                    and self.metadata.get("thumbnail_frame_timestamp") != self.selected_candidate.timestamp):
                self.thumbnail_path_var.set("")
                self.metadata["thumbnail_path"] = None
                self._show_thumbnail(None)
            self._live_preview_enabled = self.metadata.get("thumbnail_source") != "user_uploaded"
            self.status_var.set(f"Selected the 130%-zoomed frame at {self.selected_candidate.timestamp:.1f}s; the untouched source PNG is saved beside it.")
            if self._live_preview_enabled:
                self._schedule_live_thumbnail_preview()

    def _on_thumbnail_hook_changed(self, *_args) -> None:
        if (not self._live_preview_enabled or self.selected_candidate is None
                or self.metadata.get("thumbnail_source") == "user_uploaded"):
            return
        headline = " ".join(self.hook_var.get().split())
        if not headline or len(headline) > 80:
            return
        self._schedule_live_thumbnail_preview()

    def _schedule_live_thumbnail_preview(self) -> None:
        if self._live_preview_after_id is not None:
            try:
                self.after_cancel(self._live_preview_after_id)
            except Exception:
                pass
        self._live_preview_after_id = self.after(500, self._render_live_thumbnail_preview)

    def _render_live_thumbnail_preview(self) -> None:
        self._live_preview_after_id = None
        if (not self._live_preview_enabled or self.selected_candidate is None
                or self.metadata.get("thumbnail_source") == "user_uploaded"):
            return
        if self._task_busy:
            self._live_preview_after_id = self.after(250, self._render_live_thumbnail_preview)
            return
        headline = " ".join(self.hook_var.get().split())
        if not headline or len(headline) > 80:
            return
        self._render_thumbnail_from_candidate(headline)

    def _candidate_folder(self) -> Path | None:
        return self.job_dir / "prepare" / "thumbnail_candidates" if self.job_dir else None

    def _open_candidate_folder(self) -> None:
        folder = self._candidate_folder()
        if folder is None:
            messagebox.showinfo("Thumbnail frames", "Select a completed video first.", parent=self)
            return
        folder.mkdir(parents=True, exist_ok=True)
        opener = getattr(os, "startfile", None)
        if opener is None:
            messagebox.showinfo("Thumbnail frames", f"The saved source and zoomed PNGs are in:\n{folder}", parent=self)
            return
        try:
            opener(str(folder))
        except OSError as exc:
            messagebox.showerror("Thumbnail frames", f"Could not open the frames folder.\n\n{exc}", parent=self)

    def _export_selected_frame(self) -> None:
        candidate = self.selected_candidate
        if candidate is None:
            messagebox.showinfo("Thumbnail frame", "Select one of the 130%-zoomed frame candidates first.", parent=self)
            return
        source = Path(candidate.zoom_frame_path or candidate.frame_path)
        if not source.is_file():
            messagebox.showerror("Thumbnail frame", "The selected zoomed frame file is missing. Rescan the frames.", parent=self)
            return
        target = filedialog.asksaveasfilename(
            parent=self, title="Export zoomed frame for custom editing", defaultextension=".png",
            initialfile=f"GMR_frame_{candidate.timestamp:.1f}s_zoom130.png",
            filetypes=(("PNG image", "*.png"),),
        )
        if not target:
            return
        destination = Path(target)
        try:
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)
            self.status_var.set(f"Exported the full-resolution 130%-zoomed PNG: {destination}")
        except OSError as exc:
            messagebox.showerror("Thumbnail frame", f"Could not export the selected image.\n\n{exc}", parent=self)

    def _select_chapter(self, _event=None) -> None:
        selected = self.chapter_tree.selection()
        if selected:
            self.chapter_title_var.set(str(self.chapter_tree.item(selected[0], "values")[1]))

    def _update_chapter(self) -> None:
        selected = self.chapter_tree.selection()
        if not selected:
            messagebox.showinfo("Chapter title", "Select a chapter first.", parent=self)
            return
        title = " ".join(self.chapter_title_var.get().split())
        if not title or len(title.split()) > 3:
            messagebox.showerror("Chapter title", "Use a non-empty cinematic title of at most three words.", parent=self)
            return
        values = list(self.chapter_tree.item(selected[0], "values"))
        values[1] = title
        self.chapter_tree.item(selected[0], values=values)

    def _browse_source(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose the original source video",
            filetypes=(("Video files", "*.mp4 *.mkv *.mov *.webm *.avi"), ("All files", "*.*")),
        )
        if path:
            self.source_video_var.set(path)
            if self.job_dir:
                self._scan_candidates(force=True)

    def _browse_logo(self) -> None:
        path = filedialog.askopenfilename(
            parent=self, title="Choose optional GMR logo", filetypes=(("Images", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")),
        )
        if path:
            self.logo_path_var.set(path)

    def _browse_thumbnail(self) -> None:
        if self.job_dir is None:
            messagebox.showinfo("Thumbnail", "Select a completed job first.", parent=self)
            return
        path = filedialog.askopenfilename(
            parent=self, title="Choose your thumbnail", filetypes=(("JPEG or PNG", "*.jpg *.jpeg *.png"),),
        )
        if not path:
            return
        source = Path(path)
        target_dir = self.job_dir / "prepare"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"user_thumbnail{source.suffix.lower()}"
        try:
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
            self.thumbnail_path_var.set(str(target.resolve()))
            self.metadata["thumbnail_path"] = str(target.resolve())
            self.metadata["thumbnail_source"] = "user_uploaded"
            self._show_thumbnail(target)
            self.status_var.set("Your thumbnail was copied into this job folder unchanged.")
        except Exception as exc:
            messagebox.showerror("Thumbnail", f"Could not copy the selected image.\n\n{exc}", parent=self)

    def _generate_thumbnail(self, on_ready: Callable[[], None] | None = None) -> None:
        if self._task_busy:
            return
        if self._live_preview_after_id is not None:
            try:
                self.after_cancel(self._live_preview_after_id)
            except Exception:
                pass
            self._live_preview_after_id = None
        if self.job_dir is None or self.selected_candidate is None:
            messagebox.showinfo("Thumbnail", "Select one of the original-video frame candidates first.", parent=self)
            return
        try:
            current_metadata = self._collect_metadata()
        except Exception as exc:
            messagebox.showerror("Thumbnail", str(exc), parent=self)
            return
        self._render_thumbnail_from_candidate(current_metadata["thumbnail_hook"], on_ready)

    def _render_thumbnail_from_candidate(self, headline: str, on_ready: Callable[[], None] | None = None) -> None:
        if self._task_busy or self.job_dir is None or self.selected_candidate is None:
            return
        candidate = self.selected_candidate
        job_dir = self.job_dir
        output = job_dir / "prepare" / "gmr_thumbnail.jpg"
        logo = self.logo_path_var.get().strip()
        frame_source = candidate.zoom_frame_path or candidate.frame_path

        def completed(path: Path) -> None:
            self._thumbnail_ready(path)
            if on_ready is not None:
                on_ready()

        self._start_task(
            "Refreshing the thumbnail preview with correctly shaped Burmese text…",
            lambda: render_gmr_thumbnail(frame_source, output, headline,
                                         font_path=self.font_path, logo_path=logo or None,
                                         ffmpeg_path=self.tool("ffmpeg")),
            completed,
        )

    def _thumbnail_ready(self, path: Path) -> None:
        self.thumbnail_path_var.set(str(path.resolve()))
        self.metadata["thumbnail_path"] = str(path.resolve())
        self.metadata["thumbnail_source"] = "generated_from_original_frame"
        if self.selected_candidate:
            self.metadata["thumbnail_frame_timestamp"] = self.selected_candidate.timestamp
            self.metadata["thumbnail_zoom_percent"] = 130
            self.metadata["thumbnail_source_frame_path"] = self.selected_candidate.frame_path
            self.metadata["thumbnail_zoom_frame_path"] = self.selected_candidate.zoom_frame_path
        self._show_thumbnail(path)
        self.status_var.set("GMR thumbnail generated at 1280×720. Review it before saving the Prepare draft.")

    def _show_thumbnail(self, path: Path | None) -> None:
        self._thumbnail_photo = None
        if path is None or not path.is_file():
            self.thumbnail_preview.configure(image="", text="Generate a thumbnail or choose your own image.")
            return
        try:
            from PIL import Image, ImageTk
            with Image.open(path) as opened:
                preview = opened.convert("RGB")
                preview.thumbnail((300, 169), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(preview, master=self)
            self._thumbnail_photo = photo
            self.thumbnail_preview.configure(image=photo, text="")
        except Exception:
            self.thumbnail_preview.configure(image="", text=f"Thumbnail selected: {path.name}")

    def _chapters_from_ui(self) -> list[dict[str, Any]]:
        old_by_id: dict[str, dict[str, Any]] = {}
        for row in self.metadata.get("chapters") or []:
            if isinstance(row, dict):
                old_by_id[str(row.get("start_id", ""))] = dict(row)
        chapters: list[dict[str, Any]] = []
        for item in self.chapter_tree.get_children():
            timestamp, title, source_id = self.chapter_tree.item(item, "values")
            old = old_by_id.get(str(source_id), {})
            seconds = self._parse_timestamp(str(timestamp))
            chapters.append({
                **old,
                "timestamp": str(timestamp),
                "start_seconds": seconds,
                "title": str(title).strip(),
                "start_id": int(source_id) if str(source_id).lstrip("+-").isdigit() else old.get("start_id", 0),
            })
        return chapters

    @staticmethod
    def _parse_timestamp(value: str) -> float:
        parts = value.strip().split(":")
        if len(parts) not in (2, 3) or any(not part.isdigit() for part in parts):
            raise ValueError(f"Invalid chapter timestamp: {value!r}")
        numbers = [int(part) for part in parts]
        if len(numbers) == 2:
            minutes, seconds = numbers
            if seconds >= 60:
                raise ValueError(f"Invalid chapter timestamp: {value!r}")
            return float(minutes * 60 + seconds)
        hours, minutes, seconds = numbers
        if minutes >= 60 or seconds >= 60:
            raise ValueError(f"Invalid chapter timestamp: {value!r}")
        return float(hours * 3600 + minutes * 60 + seconds)

    def _review_fields(self) -> dict[str, Any]:
        preserved = {
            key: self.manifest[key]
            for key in ("captions_path", "caption_language", "caption_name", "playlist_id", "publish_at",
                        "default_language", "localizations")
            if key in self.manifest
        }
        if hasattr(self, "caption_path_var"):
            preserved["captions_path"] = self.caption_path_var.get().strip() or None
        if hasattr(self, "caption_language_var"):
            preserved["caption_language"] = self.caption_language_var.get().strip() or "my"
        if hasattr(self, "caption_name_var"):
            preserved["caption_name"] = self.caption_name_var.get().strip() or "Burmese captions"
        if hasattr(self, "playlist_id_var"):
            preserved["playlist_id"] = self.playlist_id_var.get().strip() or None
        return {
            **preserved,
            "privacy_status": self.privacy_var.get().strip().lower(),
            "notify_subscribers": bool(self.notify_var.get()),
            "made_for_kids": None if self.made_for_kids_var.get() == "Not reviewed" else self.made_for_kids_var.get() == "Yes",
            "contains_synthetic_media": None if self.synthetic_var.get() == "Not reviewed" else self.synthetic_var.get() == "Yes",
            "rights_reviewed": bool(self.rights_reviewed_var.get()),
            "ai_disclosure_reviewed": bool(self.ai_reviewed_var.get()),
            "thumbnail_path": self.thumbnail_path_var.get().strip() or None,
        }

    def _collect_metadata(self) -> dict[str, Any]:
        if self.job_dir is None:
            raise ValueError("Select a completed job first.")
        if self.is_busy():
            raise ValueError("The Recap render is still running; wait before editing the Prepare draft.")
        title = " ".join(self.title_var.get().split())
        description = self.description.get("1.0", "end-1c").strip()
        if not title or not description:
            raise ValueError("Public title and Burmese description are required.")
        english_title = " ".join(self.english_title_var.get().split())
        english_description = self.english_description.get("1.0", "end-1c").strip()
        if bool(english_title) != bool(english_description):
            raise ValueError("Either provide both English localization fields or leave both empty.")
        chapters = self._chapters_from_ui()
        video = self._video_path(self.job_dir, self.metadata)
        if video is None:
            raise ValueError("The final rendered video is unavailable.")
        caption_path = canonical_burmese_srt_path(video)
        if not caption_path.is_file():
            raise ValueError(
                "The final narration SRT is missing from its required location:\n"
                f"{caption_path}\n\nRegenerate the final narration SRT before preparing the upload."
            )
        try:
            caption_text = caption_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"The selected SRT could not be read as UTF-8: {exc}") from exc
        if not has_timed_srt(caption_text):
            raise ValueError("The canonical final narration SRT has no valid start/end timecodes.")
        caption_name = " ".join(self.caption_name_var.get().split())
        if not caption_name or len(caption_name) > 150:
            raise ValueError("Enter a Burmese caption track name of at most 150 characters.")
        self.caption_path_var.set(str(caption_path.resolve()))
        thumbnail_hook = " ".join(self.hook_var.get().split())
        if not thumbnail_hook or len(thumbnail_hook) > 80:
            raise ValueError("Enter a concise Burmese thumbnail hook, up to 80 characters.")
        hashtags = normalize_hashtags(self.hashtags_var.get())
        data = dict(self.metadata)
        if self.fallback_review_required and not self.fallback_review_var.get():
            raise ValueError(
                "This draft contains generic fallback metadata. Replace the copy and review the chapters, "
                "then check the fallback acknowledgment before saving or preparing an upload."
            )
        localizations = dict(data.get("localizations")) if isinstance(data.get("localizations"), dict) else {}
        if english_title and english_description:
            localizations["en"] = {"title": english_title, "description_body": english_description}
        else:
            localizations.pop("en", None)
        data.update({
            "title": title,
            "description_body": description,
            "default_language": "my",
            "captions_path": str(caption_path.resolve()),
            "caption_language": "my",
            "caption_name": caption_name,
            "localizations": localizations,
            "localizations_reviewed": True,
            "hashtags": hashtags,
            "thumbnail_hook": thumbnail_hook,
            "tags": [tag.strip() for tag in re.split(r"[,\n]", self.tags_var.get()) if tag.strip()],
            "chapters": chapters,
            "thumbnail_path": self.thumbnail_path_var.get().strip() or None,
            "thumbnail_logo_path": self.logo_path_var.get().strip() or None,
            "review_fields": self._review_fields(),
        })
        if self.fallback_review_required:
            data["fallback_review_acknowledged"] = True
        validate_public_copy_excludes_official_titles(data)
        if not re.search(r"[\u1000-\u109F]", title) or not re.search(r"[\u1000-\u109F]", description):
            raise ValueError("Public title and description must contain Burmese text.")
        if data["thumbnail_hook"] and not re.search(r"[\u1000-\u109F]", data["thumbnail_hook"]):
            raise ValueError("Thumbnail hook must contain Burmese text.")
        data["final_video_path"] = str(video)
        return data

    def _save_draft(self, *, quiet: bool = False) -> Path | None:
        try:
            data = self._collect_metadata()
            assert self.job_dir is not None
            old_chapter_titles = [str(row.get("title") or "") for row in self.metadata.get("chapters", [])
                                  if isinstance(row, dict)]
            new_chapter_titles = [str(row.get("title") or "") for row in data.get("chapters", [])]
            chapter_titles_changed = old_chapter_titles != new_chapter_titles
            chapter_visuals_stale = chapter_titles_changed or self._chapter_density_migrated
            video = Path(data["final_video_path"])
            if data.get("thumbnail_path"):
                thumb = Path(str(data["thumbnail_path"]))
                if not thumb.is_file():
                    raise ValueError("Selected thumbnail file is missing.")
                if thumb.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                    raise ValueError("Upload thumbnails must be JPEG or PNG files.")
            else:
                thumb = None
            manifest = metadata_to_manifest(data, video_path=video, job_key=str(data.get("idempotency_key") or self.job_dir.name))
            metadata_path = self.job_dir / "youtube_metadata.json"
            manifest_path = self.job_dir / "youtube_upload_manifest.json"
            data["description"] = manifest["description"]
            data["review_fields"] = self._review_fields()
            metadata_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self.metadata = data
            self.manifest = manifest
            if not quiet:
                status = "Prepare draft saved. Publisher gates remain active; nothing was uploaded."
                if chapter_visuals_stale:
                    status += " Run START / RESUME to update the on-screen chapter cards; completed TTS is reused."
                self.status_var.set(status)
                self.on_log(f"💾 YouTube Prepare draft saved: {metadata_path}")
                note = ("\n\nThe on-screen typewriter chapter titles update when you return to Recap and press START / RESUME; "
                        "completed narration is reused." if chapter_visuals_stale else "")
                messagebox.showinfo("Prepare draft saved", f"Saved reviewed metadata and private-by-default manifest.{note}\n\n{manifest_path}", parent=self)
            return manifest_path
        except Exception as exc:
            if not quiet:
                messagebox.showerror("Prepare draft", str(exc), parent=self)
            else:
                self.status_var.set(str(exc))
            return None

    def _preview_mcp(self) -> None:
        if self._task_busy:
            return
        if not self._thumbnail_is_ready():
            if self.selected_candidate is not None:
                self._generate_thumbnail(on_ready=self._preview_mcp)
                return
            messagebox.showinfo(
                "Publisher preview",
                "Choose one of the suggested frames or choose your own thumbnail. "
                "A selected frame is turned into a GMR thumbnail automatically when you preview.",
                parent=self,
            )
            return
        manifest_path = self._save_draft(quiet=True)
        if not manifest_path:
            return
        self._call_mcp("preview_upload", {"manifest_path": str(manifest_path)}, self._show_mcp_preview)

    def _show_mcp_preview(self, result: Any) -> None:
        text = json.dumps(result, ensure_ascii=False, indent=2)
        self.status_var.set(f"Publisher preview status: {result.get('status', 'unknown') if isinstance(result, dict) else 'unknown'}")
        messagebox.showinfo("Publisher MCP preview — no network upload", text[:7000], parent=self)

    def _upload_mcp(self) -> None:
        if self._task_busy:
            return
        if not self._thumbnail_is_ready():
            if self.selected_candidate is not None:
                self._generate_thumbnail(on_ready=self._upload_mcp)
                return
            messagebox.showinfo(
                "Upload",
                "Choose one of the suggested frames or choose your own thumbnail. "
                "A selected frame is turned into a GMR thumbnail automatically before the upload review.",
                parent=self,
            )
            return
        manifest_path = self._save_draft(quiet=True)
        if not manifest_path:
            return
        self._pending_upload_manifest = manifest_path
        self._call_mcp("preview_upload", {"manifest_path": str(manifest_path)}, self._upload_after_preview)

    def _thumbnail_is_ready(self) -> bool:
        value = str(self.thumbnail_path_var.get() or "").strip()
        return bool(value) and Path(value).is_file()

    def _upload_after_preview(self, result: Any) -> None:
        if not isinstance(result, dict) or result.get("status") != "ready_for_review":
            messagebox.showwarning(
                "Upload blocked by review gates",
                json.dumps(result, ensure_ascii=False, indent=2)[:7000], parent=self,
            )
            return
        manifest_path = self._pending_upload_manifest
        if manifest_path is None or self.job_dir is None:
            return
        manifest = dict(result.get("manifest") or {})
        title = str(manifest.get("title") or self.title_var.get())
        video_path = str(manifest.get("video_path") or "")
        privacy = str(manifest.get("privacy_status") or self.privacy_var.get())
        description = str(manifest.get("description") or self.description.get("1.0", "end-1c"))
        tags = manifest.get("tags") or []
        localizations = manifest.get("localizations") if isinstance(manifest.get("localizations"), dict) else {}
        localized_lines = []
        for language, localized in localizations.items():
            if not isinstance(localized, dict):
                continue
            localized_lines.append(
                f"[{language}] Title: {localized.get('title', '')}\n"
                f"[{language}] Description and timestamp chapters:\n{localized.get('description', '')}"
            )
        localized_summary = (
            "Localized metadata:\n" + "\n\n".join(localized_lines)
            if localized_lines else "Localized metadata: none"
        )
        prior_upload = manifest.get("prior_upload") if isinstance(manifest.get("prior_upload"), dict) else {}
        video_already_uploaded = prior_upload.get("status") == "complete"
        confirmation_heading = (
            "This video is already uploaded. Set/verify its Burmese spoken-audio language and attach/reconcile its SRT? "
            "The video will not be sent again."
            if video_already_uploaded else "Upload this reviewed video, set its Burmese spoken-audio language, and attach its timed SRT now?"
        )
        caption_path_display = manifest.get("captions_path") or (
            self.caption_path_var.get() if hasattr(self, "caption_path_var") else "none"
        )
        exact = (
            f"{confirmation_heading}\n\n"
            f"Title: {title}\nPrivacy: {privacy}\nVideo: {video_path}\n"
            f"Metadata language: Burmese ({manifest.get('default_language') or 'my'}; snippet.defaultLanguage)\n"
            f"Spoken-audio language: Burmese ({manifest.get('spoken_audio_language') or 'my'}; snippet.defaultAudioLanguage, set after insert).\n"
            f"Thumbnail: {manifest.get('thumbnail_path') or self.thumbnail_path_var.get()}\n"
            f"Tags: {', '.join(str(tag) for tag in tags)}\n"
            f"Timed Burmese SRT: {caption_path_display}\n"
            f"Caption language / track name: {manifest.get('caption_language') or 'my'} / {manifest.get('caption_name') or 'Burmese captions'}\n"
            "Language/caption behavior: set spoken-audio language and upload/reconcile the SRT after video insert; on retry, repair only missing stages without resending the video.\n"
            f"Optional playlist ID: {manifest.get('playlist_id') or 'none'} (not added by this video-insert action)\n"
            f"Made for kids: {manifest.get('made_for_kids')}\n"
            f"Contains synthetic/altered media: {manifest.get('contains_synthetic_media')}\n"
            f"Rights reviewed: {manifest.get('rights_reviewed')}\n"
            f"AI disclosure reviewed: {manifest.get('ai_disclosure_reviewed')}\n"
            f"Notify subscribers: {manifest.get('notify_subscribers')}\n\n"
            f"{localized_summary}\n\n"
            f"Description and timestamp chapters:\n{description}\n\n"
            "Confirming authorizes the publisher MCP to send the video if it is not already uploaded, then attach/reconcile the timed Burmese SRT. Playlist insertion remains a separate action."
        )
        if not self._confirm_upload(exact):
            self.status_var.set("Upload cancelled; the saved draft remains available.")
            return
        attempt_manifest = self.job_dir / "youtube_upload_attempt_manifest.json"
        try:
            attempt_manifest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_path, attempt_manifest)
        except OSError as exc:
            messagebox.showerror(
                "Upload not started",
                f"Could not preserve the exact reviewed manifest for safe retry/recovery. No upload was sent.\n\n{exc}",
                parent=self,
            )
            return
        self._pending_upload_manifest = attempt_manifest
        self._call_mcp("upload_video", {
            "manifest_path": str(attempt_manifest), "confirm_upload": True,
        }, self._upload_complete)

    def _confirm_upload(self, payload: str) -> bool:
        dialog = tk.Toplevel(self)
        dialog.title("Confirm YouTube upload")
        dialog.transient(self.winfo_toplevel())
        dialog.geometry("780x620")
        dialog.minsize(620, 440)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(1, weight=1)
        ttk.Label(dialog, text="Review the exact upload payload. Nothing is sent until you press Upload now.",
                  wraplength=740).grid(row=0, column=0, sticky="ew", padx=12, pady=10)
        panel = ttk.Frame(dialog)
        panel.grid(row=1, column=0, sticky="nsew", padx=12)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        text = tk.Text(panel, wrap="word", height=20)
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(panel, orient="vertical", command=text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scrollbar.set)
        text.insert("1.0", payload)
        text.configure(state="disabled")
        result = {"confirmed": False}
        buttons = ttk.Frame(dialog, padding=10)
        buttons.grid(row=2, column=0, sticky="e")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Upload now", command=lambda: (result.__setitem__("confirmed", True), dialog.destroy())).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.grab_set()
        dialog.wait_window()
        return bool(result["confirmed"])

    def _upload_complete(self, result: Any) -> None:
        video_id = str(result.get("video_id") or "").strip() if isinstance(result, dict) else ""
        if video_id:
            self.video_id_var.set(video_id)
            if self.job_dir is not None:
                try:
                    (self.job_dir / "youtube_publish_result.json").write_text(
                        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8",
                    )
                except OSError as exc:
                    self.on_log(f"Could not save the YouTube publish result sidecar: {exc}")
        status = str(result.get("status") or "finished") if isinstance(result, dict) else "finished"
        caption_status = str(result.get("caption_status") or "") if isinstance(result, dict) else ""
        suffix = f" — video {video_id}" if video_id else ""
        if caption_status:
            suffix += f" — captions: {caption_status}"
        self.status_var.set(f"Publisher MCP result: {status}{suffix}")
        messagebox.showinfo("Publisher MCP result", json.dumps(result, ensure_ascii=False, indent=2)[:7000], parent=self)

    def _check_publisher_setup(self) -> None:
        publisher_env = self._publisher_environment()

        def inspect() -> dict[str, Any]:
            root = str(self.repository_root)
            if root not in sys.path:
                sys.path.insert(0, root)
            from youtube_publisher.mcp_client import check_publisher_setup
            return check_publisher_setup(self.repository_root, publisher_env)

        self._start_task("Checking the local Publisher MCP setup…", inspect, self._show_publisher_setup)

    def _show_publisher_setup(self, report: dict[str, Any]) -> None:
        lines = [
            f"Preview ready: {'Yes' if report.get('ready_for_preview') else 'No'}",
            f"Upload ready: {'Yes' if report.get('ready_for_upload') else 'No'}",
            f"App Python: {report.get('python_executable')}",
            f"OAuth client file: {report.get('oauth_client_path')}",
            f"Saved upload authorization: {'Present' if report.get('upload_token_exists') else 'Not yet; first upload will open the Google consent flow.'}",
            f"Caption authorization: {'Present' if report.get('extended_token_exists') else 'Not yet; the first confirmed push with an SRT will request the broader YouTube captions scope before sending video bytes.'}",
        ]
        issues = report.get("issues") or []
        if issues:
            lines.extend(["", "Needs attention:", *[f"• {item}" for item in issues]])
        if not report.get("mcp_v2_server_ready") or not all((report.get("youtube_api_dependencies") or {}).values()):
            lines.extend(["", "Install command for this exact Python environment:", str(report.get("install_command") or "")])
        self.status_var.set("Publisher setup checked locally; no network request was made.")
        messagebox.showinfo("Publisher MCP setup", "\n".join(lines), parent=self)

    def _open_publisher_tools(self) -> None:
        if self.job_dir is None:
            messagebox.showinfo("Publisher tools", "Select a completed video first.", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("Publisher MCP tools")
        dialog.transient(self.winfo_toplevel())
        dialog.geometry("760x500")
        dialog.minsize(640, 420)
        dialog.columnconfigure(0, weight=1)
        ttk.Label(
            dialog,
            text="Optional follow-up actions for a published video. Status, captions and playlist tools may request the broader YouTube authorization scope.",
            wraplength=720,
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))

        video = ttk.LabelFrame(dialog, text="YouTube video", padding=8)
        video.grid(row=1, column=0, sticky="ew", padx=12, pady=5)
        video.columnconfigure(1, weight=1)
        ttk.Label(video, text="Video ID").grid(row=0, column=0, sticky="w", padx=(0, 7))
        ttk.Entry(video, textvariable=self.video_id_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(video, text="Check processing status", command=self._check_video_status).grid(
            row=0, column=2, padx=(6, 0))
        ttk.Button(video, text="Set / retry thumbnail", command=self._set_video_thumbnail).grid(
            row=0, column=3, padx=(6, 0))

        captions = ttk.LabelFrame(dialog, text="Optional Burmese caption track", padding=8)
        captions.grid(row=2, column=0, sticky="ew", padx=12, pady=5)
        captions.columnconfigure(1, weight=1)
        ttk.Label(captions, text="Caption file").grid(row=0, column=0, sticky="w", padx=(0, 7))
        ttk.Entry(captions, textvariable=self.caption_path_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(captions, text="Browse…", command=self._browse_caption_file).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(captions, text="Language").grid(row=1, column=0, sticky="w", padx=(0, 7), pady=(5, 0))
        ttk.Entry(captions, textvariable=self.caption_language_var, width=12).grid(row=1, column=1, sticky="w", pady=(5, 0))
        ttk.Label(captions, text="Track name").grid(row=2, column=0, sticky="w", padx=(0, 7), pady=(5, 0))
        ttk.Entry(captions, textvariable=self.caption_name_var).grid(row=2, column=1, sticky="ew", pady=(5, 0))
        ttk.Button(captions, text="Upload caption track…", command=self._upload_caption_track).grid(
            row=2, column=2, padx=(6, 0), pady=(5, 0))

        playlist = ttk.LabelFrame(dialog, text="Optional playlist", padding=8)
        playlist.grid(row=3, column=0, sticky="ew", padx=12, pady=5)
        playlist.columnconfigure(1, weight=1)
        ttk.Label(playlist, text="Playlist ID").grid(row=0, column=0, sticky="w", padx=(0, 7))
        ttk.Entry(playlist, textvariable=self.playlist_id_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(playlist, text="Add video to playlist…", command=self._add_video_to_playlist).grid(
            row=0, column=2, padx=(6, 0))

        recovery = ttk.LabelFrame(dialog, text="Interrupted upload recovery", padding=8)
        recovery.grid(row=4, column=0, sticky="ew", padx=12, pady=5)
        ttk.Label(
            recovery,
            text="Use only after checking the correct channel in YouTube Studio. This updates the local retry ledger; it never uploads or deletes a video.",
            wraplength=660,
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(recovery, text="Reconcile interrupted upload…", command=self._reconcile_uncertain_upload).grid(
            row=1, column=0, sticky="w", pady=(5, 0))
        ttk.Button(dialog, text="Close", command=dialog.destroy).grid(row=5, column=0, sticky="e", padx=12, pady=10)

    def _video_id(self) -> str:
        video_id = self.video_id_var.get().strip()
        if not video_id or any(char.isspace() for char in video_id):
            raise ValueError("Enter a valid YouTube video ID first.")
        return video_id

    def _confirm_extended_scope(self, action: str) -> bool:
        return messagebox.askyesno(
            "YouTube authorization",
            f"{action}\n\nThis optional action may request Google's broader YouTube `youtube.force-ssl` authorization. Continue?",
            parent=self,
        )

    def _check_video_status(self) -> None:
        try:
            video_id = self._video_id()
        except ValueError as exc:
            messagebox.showinfo("Video status", str(exc), parent=self)
            return
        if self._confirm_extended_scope("Check upload processing and visibility status (read-only)."):
            self._call_mcp("get_video_status", {"video_id": video_id}, self._show_publisher_action_result)

    def _set_video_thumbnail(self) -> None:
        try:
            video_id = self._video_id()
        except ValueError as exc:
            messagebox.showinfo("Set thumbnail", str(exc), parent=self)
            return
        image_path = Path(self.thumbnail_path_var.get().strip())
        if not image_path.is_file():
            messagebox.showinfo("Set thumbnail", "Choose or generate a JPEG/PNG thumbnail first.", parent=self)
            return
        if messagebox.askyesno(
            "Confirm thumbnail change",
            f"Set or replace the thumbnail for video {video_id}?\n\nImage: {image_path}\n\nThis changes the thumbnail on YouTube.",
            parent=self,
        ):
            self._call_mcp("set_custom_thumbnail", {
                "video_id": video_id, "image_path": str(image_path.resolve()), "confirm_action": True,
            }, self._show_publisher_action_result)

    def _browse_caption_file(self) -> None:
        if self.job_dir is None:
            return
        path = filedialog.askopenfilename(
            parent=self, title="Choose a caption file",
            filetypes=(("Caption files", "*.srt *.vtt *.sbv *.ttml *.xml"), ("All files", "*.*")),
        )
        if not path:
            return
        source = Path(path)
        target_dir = self.job_dir / "prepare" / "captions"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / source.name
        try:
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
            self.caption_path_var.set(str(target.resolve()))
            self.status_var.set(f"Caption file copied into the job folder: {target.name}")
        except OSError as exc:
            messagebox.showerror("Caption file", f"Could not copy the selected caption file.\n\n{exc}", parent=self)

    def _open_caption_file(self) -> None:
        value = self.caption_path_var.get().strip()
        path = Path(value) if value else None
        if path is None or not path.is_file():
            messagebox.showinfo("Timed Burmese SRT", "No timed SRT file is selected. Use Browse to choose one.", parent=self)
            return
        opener = getattr(os, "startfile", None)
        if opener is None:
            messagebox.showinfo("Timed Burmese SRT", f"Review this SRT file:\n{path}", parent=self)
            return
        try:
            opener(str(path))
        except OSError as exc:
            messagebox.showerror("Timed Burmese SRT", f"Could not open the SRT file.\n\n{exc}", parent=self)

    def _upload_caption_track(self) -> None:
        try:
            video_id = self._video_id()
        except ValueError as exc:
            messagebox.showinfo("Caption upload", str(exc), parent=self)
            return
        captions_path = Path(self.caption_path_var.get().strip())
        language = self.caption_language_var.get().strip()
        name = self.caption_name_var.get().strip()
        if not captions_path.is_file() or captions_path.suffix.lower() not in {".srt", ".vtt", ".sbv", ".ttml", ".xml"}:
            messagebox.showinfo("Caption upload", "Choose a valid SRT/VTT/SBV/TTML/XML file first.", parent=self)
            return
        if not language or not name:
            messagebox.showinfo("Caption upload", "Enter a caption language tag and track name.", parent=self)
            return
        if not self._confirm_extended_scope("Upload this caption track to the selected YouTube video."):
            return
        if messagebox.askyesno(
            "Confirm caption upload",
            f"Upload {captions_path.name} to video {video_id} as {name} ({language})?",
            parent=self,
        ):
            self._call_mcp("upload_caption_track", {
                "video_id": video_id, "captions_path": str(captions_path.resolve()),
                "language": language, "name": name, "confirm_action": True,
            }, self._show_publisher_action_result)

    def _add_video_to_playlist(self) -> None:
        try:
            video_id = self._video_id()
        except ValueError as exc:
            messagebox.showinfo("Add to playlist", str(exc), parent=self)
            return
        playlist_id = self.playlist_id_var.get().strip()
        if not playlist_id:
            messagebox.showinfo("Add to playlist", "Enter the exact YouTube playlist ID first.", parent=self)
            return
        if not self._confirm_extended_scope("Add the selected video to this YouTube playlist."):
            return
        if messagebox.askyesno(
            "Confirm playlist change",
            f"Add video {video_id} to playlist {playlist_id}?",
            parent=self,
        ):
            self._call_mcp("add_video_to_playlist", {
                "video_id": video_id, "playlist_id": playlist_id, "confirm_action": True,
            }, self._show_publisher_action_result)

    def _reconcile_uncertain_upload(self) -> None:
        if self.job_dir is None:
            return
        attempt_manifest = self.job_dir / "youtube_upload_attempt_manifest.json"
        manifest_path = attempt_manifest if attempt_manifest.is_file() else self.job_dir / "youtube_upload_manifest.json"
        if not manifest_path.is_file():
            messagebox.showinfo("Reconcile upload", "Save a Prepare draft first so its exact idempotency key is available.", parent=self)
            return
        if not messagebox.askyesno(
            "Check YouTube Studio first",
            "Have you checked the correct authorized YouTube channel in Studio for this exact upload?\n\nChoose Yes only after checking.",
            parent=self,
        ):
            return
        video_id = simpledialog.askstring(
            "Reconcile interrupted upload",
            "If the video exists, enter its YouTube video ID.\nLeave blank only if you verified that no video was created.",
            initialvalue=self.video_id_var.get().strip(), parent=self,
        )
        if video_id is None:
            return
        video_id = video_id.strip()
        if not video_id and not messagebox.askyesno(
            "Confirm no video exists",
            "I checked the correct channel and confirmed no matching video was created. Mark this exact upload as safe to retry?",
            parent=self,
        ):
            return
        self._call_mcp("reconcile_uncertain_upload", {
            "manifest_path": str(manifest_path), "video_id": video_id,
            "confirmed_not_uploaded": not bool(video_id),
        }, self._show_publisher_action_result)

    def _show_publisher_action_result(self, result: Any) -> None:
        if isinstance(result, dict):
            status = str(result.get("status") or result.get("processing_status") or "")
            if not status:
                if result.get("found") is False:
                    status = "video not found"
                elif result.get("thumbnail_set"):
                    status = "thumbnail set"
                elif result.get("caption_track_id"):
                    status = "caption track uploaded"
                elif result.get("playlist_item_id"):
                    status = "added to playlist"
                elif result.get("reconciled"):
                    status = "upload ledger reconciled"
                else:
                    status = "action completed"
            video_id = str(result.get("video_id") or "").strip()
            if video_id:
                self.video_id_var.set(video_id)
                if result.get("status") in {"complete", "uploaded"} and self.job_dir is not None:
                    try:
                        (self.job_dir / "youtube_publish_result.json").write_text(
                            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8",
                        )
                    except OSError as exc:
                        self.on_log(f"Could not save the YouTube publish result sidecar: {exc}")
            self.status_var.set(f"Publisher MCP action finished: {status}")
        messagebox.showinfo("Publisher MCP result", json.dumps(result, ensure_ascii=False, indent=2)[:7000], parent=self)

    def _publisher_environment(self) -> dict[str, str]:
        env_path = Path(str(self.environment_path() or "")).expanduser()
        if not env_path.is_file():
            return {}
        values: dict[str, str] = {}
        try:
            for line in env_path.read_text(encoding="utf-8-sig").splitlines():
                row = line.strip()
                if not row or row.startswith("#"):
                    continue
                if row.startswith("export "):
                    row = row[7:].lstrip()
                key, separator, value = row.partition("=")
                key = key.strip()
                if not separator or key not in _PUBLISHER_ENV_KEYS:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    value = value[1:-1]
                else:
                    value = value.split(" #", 1)[0].strip()
                values[key] = value
        except (OSError, UnicodeError):
            return {}
        return values

    def _call_mcp(self, tool_name: str, arguments: dict[str, Any], on_result: Callable[[Any], None]) -> None:
        publisher_env = self._publisher_environment()
        def invoke():
            root = str(self.repository_root)
            if root not in sys.path:
                sys.path.insert(0, root)
            from youtube_publisher.mcp_client import call_tool
            return call_tool(tool_name, arguments, repository_root=self.repository_root,
                             environment=publisher_env,
                             progress_callback=lambda text: self._task_queue.put(("progress", text)))
        self._start_task(f"Calling publisher MCP tool: {tool_name}…", invoke, on_result)

    def _start_task(self, message: str, work: Callable[[], Any], on_success: Callable[[Any], None]) -> None:
        if self._task_busy:
            return
        self._task_busy = True
        self.status_var.set(message)

        def runner() -> None:
            try:
                self._task_queue.put(("result", work()))
            except Exception as exc:
                self._task_queue.put(("error", exc))

        threading.Thread(target=runner, daemon=True).start()

        def poll() -> None:
            try:
                kind, value = self._task_queue.get_nowait()
            except queue.Empty:
                if self.winfo_exists():
                    self.after(100, poll)
                return
            if kind == "progress":
                self.status_var.set(str(value))
                if self.winfo_exists():
                    self.after(100, poll)
                return
            self._task_busy = False
            if kind == "result":
                on_success(value)
            else:
                self.status_var.set(f"Prepare action failed: {value}")
                detail = str(value)
                if "uncertain" in detail.casefold() or "ambiguous" in detail.casefold():
                    detail += "\n\nCheck the authorized YouTube channel in Studio, then use Publisher tools → Reconcile interrupted upload. Do not blindly retry."
                messagebox.showerror("Prepare", detail, parent=self)
        self.after(100, poll)
