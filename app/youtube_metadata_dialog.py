from __future__ import annotations

import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from youtube_metadata import metadata_to_manifest, validate_chapters


class YouTubeMetadataDialog(tk.Toplevel):
    def __init__(self, master, *, metadata_path: Path, on_saved: Callable[[], None] | None = None):
        super().__init__(master)
        self.metadata_path = Path(metadata_path)
        self.on_saved = on_saved
        self.data = json.loads(self.metadata_path.read_text(encoding="utf-8"))
        self.title("YouTube Metadata — Review / Edit")
        self.geometry("860x760")
        self.minsize(720, 620)
        self.transient(master)
        self.grab_set()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        wrap = ttk.Frame(self, padding=12)
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.columnconfigure(1, weight=1)
        wrap.rowconfigure(5, weight=1)

        ttk.Label(wrap, text="YouTube title").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        self.title_var = tk.StringVar(value=str(self.data.get("title") or ""))
        ttk.Entry(wrap, textvariable=self.title_var).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(wrap, text="GMR suffix is applied automatically.", foreground="#697386").grid(
            row=1, column=1, sticky="w")

        ttk.Label(wrap, text="Tags (comma-separated)").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        self.tags_var = tk.StringVar(value=", ".join(self.data.get("tags") or []))
        ttk.Entry(wrap, textvariable=self.tags_var).grid(row=2, column=1, sticky="ew", pady=4)

        ttk.Label(wrap, text="Description (Burmese trailer copy)").grid(row=3, column=0, sticky="nw", padx=(0, 10), pady=4)
        self.description = tk.Text(wrap, height=8, wrap="word", undo=True)
        self.description.grid(row=3, column=1, sticky="nsew", pady=4)
        self.description.insert("1.0", str(self.data.get("description_body") or ""))

        ttk.Label(wrap, text="Timestamp chapters").grid(row=4, column=0, sticky="nw", padx=(0, 10), pady=8)
        chapter_frame = ttk.Frame(wrap)
        chapter_frame.grid(row=4, column=1, sticky="nsew", pady=6)
        chapter_frame.columnconfigure(0, weight=1)
        chapter_frame.rowconfigure(0, weight=1)
        self.chapters = ttk.Treeview(chapter_frame, columns=("time", "title", "id"), show="headings", height=8)
        for col, label, width in (("time", "Time", 100), ("title", "On-screen / chapter title", 420), ("id", "Source ID", 90)):
            self.chapters.heading(col, text=label)
            self.chapters.column(col, width=width, anchor="w", stretch=(col == "title"))
        self.chapters.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(chapter_frame, orient="vertical", command=self.chapters.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.chapters.configure(yscrollcommand=scroll.set)
        for item in self.data.get("chapters") or []:
            self.chapters.insert("", "end", values=(item.get("timestamp", ""), item.get("title", ""), item.get("start_id", "")))

        ttk.Label(wrap, text="Select a chapter, edit its title below, then click Update title.",
                  foreground="#697386").grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))
        edit_row = ttk.Frame(wrap)
        edit_row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(5, 6))
        edit_row.columnconfigure(0, weight=1)
        self.chapter_title_var = tk.StringVar()
        ttk.Entry(edit_row, textvariable=self.chapter_title_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(edit_row, text="Update title", command=self._update_chapter).grid(row=0, column=1, padx=(7, 0))
        self.chapters.bind("<<TreeviewSelect>>", self._select_chapter)
        self.chapters.bind("<Double-1>", self._begin_chapter_edit)

        actions = ttk.Frame(wrap)
        actions.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        actions.columnconfigure(0, weight=1)
        ttk.Label(actions, text="Upload remains separate and requires the publisher's review gates.",
                  foreground="#697386").grid(row=0, column=0, sticky="w")
        ttk.Button(actions, text="Save Metadata", command=self._save).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(actions, text="Close", command=self.destroy).grid(row=0, column=2, padx=(8, 0))

    def _select_chapter(self, _event=None) -> None:
        selected = self.chapters.selection()
        if selected:
            self.chapter_title_var.set(str(self.chapters.item(selected[0], "values")[1]))

    def _update_chapter(self) -> None:
        selected = self.chapters.selection()
        if not selected:
            messagebox.showinfo("Chapter title", "Select a chapter first.", parent=self)
            return
        title = " ".join(self.chapter_title_var.get().split())
        if not title or len(title.split()) > 3:
            messagebox.showerror("Chapter title", "Use a non-empty title of at most three words.", parent=self)
            return
        values = list(self.chapters.item(selected[0], "values"))
        values[1] = title
        self.chapters.item(selected[0], values=values)

    def _begin_chapter_edit(self, event) -> None:
        row = self.chapters.identify_row(event.y)
        column = self.chapters.identify_column(event.x)
        if row and column == "#2":
            self.chapters.selection_set(row)
            self._select_chapter()

    def _save(self) -> None:
        data = dict(self.data)
        base_title = self.title_var.get().strip()
        data["title"] = base_title
        data["description_body"] = self.description.get("1.0", "end-1c").strip()
        data["tags"] = [tag.strip() for tag in self.tags_var.get().split(",") if tag.strip()]
        chapters = []
        for item_id in self.chapters.get_children():
            timestamp, title, source_id = self.chapters.item(item_id, "values")
            try:
                start_id = int(source_id)
                start_seconds = float(next(
                    float(ch.get("start_seconds", 0.0)) for ch in (self.data.get("chapters") or [])
                    if int(ch.get("start_id", -1)) == start_id
                ))
            except (TypeError, ValueError, StopIteration):
                messagebox.showerror("YouTube metadata", "A chapter no longer matches its source segment. Rebuild the plan before editing.", parent=self)
                return
            chapters.append({"timestamp": str(timestamp), "title": str(title).strip(),
                             "start_id": start_id, "start_seconds": start_seconds})
        try:
            validate_chapters(chapters, require_youtube=True)
            video_path = Path(str(data.get("final_video_path") or ""))
            if not video_path.is_file():
                raise ValueError("Final video is not available yet; finish a render first.")
            data["chapters"] = chapters
            manifest = metadata_to_manifest(data, video_path=video_path,
                                            job_key=str(data.get("idempotency_key") or self.metadata_path.parent.name))
            data["description"] = manifest["description"]
            data["review_fields"] = {
                **dict(data.get("review_fields") or {}),
                "privacy_status": manifest["privacy_status"],
                "publish_at": manifest.get("publish_at"),
                "notify_subscribers": manifest["notify_subscribers"],
                "made_for_kids": manifest["made_for_kids"],
                "contains_synthetic_media": manifest["contains_synthetic_media"],
                "rights_reviewed": manifest["rights_reviewed"],
                "ai_disclosure_reviewed": manifest["ai_disclosure_reviewed"],
                "thumbnail_path": manifest.get("thumbnail_path"),
                "playlist_id": manifest.get("playlist_id"),
            }
            self.metadata_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            manifest_path = self.metadata_path.parent / "youtube_upload_manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            messagebox.showerror("YouTube metadata", str(exc), parent=self)
            return
        if self.on_saved:
            self.on_saved()
        messagebox.showinfo(
            "YouTube metadata saved",
            "The upload manifest is ready for review. Press START / RESUME to apply edited chapter titles in the video; saved TTS and Smart Sync clips remain reusable.",
            parent=self,
        )
