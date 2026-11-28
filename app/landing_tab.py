"""Landing / intake tab: download or browse video, fetch TMDB synopsis."""
from __future__ import annotations

import threading
from pathlib import Path
from tkinter import filedialog, messagebox
import tkinter as tk
from tkinter import ttk

from youtube_downloader import download_one, is_url, RESOLUTIONS
from tmdb_service import build_movie_context, movie_details, search_movies, tmdb_api_key

BG, PANEL, FIELD, BORDER = "#0d0f14", "#151922", "#0a0c10", "#303744"
FG, MUTED, SUCCESS = "#e7eaf0", "#9da7b6", "#55d187"


class LandingTab(ttk.Frame):
    def __init__(self, master, *, cfg: dict, save, tool, logs_dir: Path, on_source_ready):
        super().__init__(master, padding=(12, 8, 12, 8))
        self.cfg = cfg
        self._save = save
        self._tool = tool
        self.logs_dir = logs_dir
        self.on_source_ready = on_source_ready
        self.formats = []
        self.search_results = []
        self.movie_context = None
        self.source_path = tk.StringVar(value="")
        self.status = tk.StringVar(value="READY")
        self._thread = None
        self._result = None
        self._error = None
        self._done_cb = None
        self.ffmpeg_path = self._tool("ffmpeg")
        self._build()
        self.after(200, self._poll)

    def _build(self):
        header = tk.Frame(self, bg=BG)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        tk.Label(header, text="Ingest / Intake", bg=BG, fg=FG, font=("Segoe UI Semibold", 15)).pack(side="left")
        tk.Label(header, text="Feed video URL or local file + movie name (TMDB synopsis for character mapping)",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left", padx=(14, 0), pady=(5, 0))

        vs = ttk.LabelFrame(self, text="Video Source", padding=8)
        vs.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        vs.columnconfigure(1, weight=1)
        ttk.Label(vs, text="URL").grid(row=0, column=0, sticky="w")
        self.url_var = tk.StringVar(value="")
        ttk.Entry(vs, textvariable=self.url_var).grid(row=0, column=1, sticky="ew", padx=(6, 6))

        ttk.Label(vs, text="Resolution").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.format_var = tk.StringVar(value="Best available")
        self.format_combo = ttk.Combobox(vs, textvariable=self.format_var, state="readonly", values=list(RESOLUTIONS))
        self.format_combo.grid(row=1, column=1, sticky="ew", padx=(6, 6), pady=(6, 0))
        self.download_btn = ttk.Button(vs, text="Download", command=self._download, style="Accent.TButton")
        self.download_btn.grid(row=1, column=2, pady=(6, 0))

        ttk.Button(vs, text="Browse local", command=self._browse_local, style="Compact.TButton").grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(vs, textvariable=self.source_path, style="Muted.TLabel", wraplength=420).grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.dl_status = ttk.Label(vs, text="", style="Muted.TLabel", wraplength=420)
        self.dl_status.grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))

        mm = ttk.LabelFrame(self, text="Movie Metadata (TMDB)", padding=8)
        mm.grid(row=1, column=1, sticky="nsew")
        mm.columnconfigure(1, weight=1)
        mm.rowconfigure(4, weight=1)
        ttk.Label(mm, text="Movie name").grid(row=0, column=0, sticky="w")
        self.movie_var = tk.StringVar(value="")
        ttk.Entry(mm, textvariable=self.movie_var).grid(row=0, column=1, sticky="ew", padx=(6, 6))
        ttk.Button(mm, text="Search", command=self._search, style="Compact.TButton").grid(row=0, column=2)
        ttk.Label(mm, text="Result").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.result_var = tk.StringVar(value="")
        self.result_combo = ttk.Combobox(mm, textvariable=self.result_var, state="readonly", values=[])
        self.result_combo.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(6, 0), pady=(6, 0))
        ttk.Button(mm, text="Fetch details", command=self._fetch_details, style="Compact.TButton").grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.synopsis = tk.Text(mm, height=8, bg=FIELD, fg=FG, relief="flat", wrap="word")
        self.synopsis.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        self.cast_label = ttk.Label(mm, text="Cast: none", style="Muted.TLabel", wraplength=420, justify="left")
        self.cast_label.grid(row=4, column=0, columnspan=3, sticky="nw", pady=(6, 0))

        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="Use selected video in Recap", command=self._use_in_recap, style="Accent.TButton").pack(side="left")
        ttk.Label(actions, textvariable=self.status, style="Status.TLabel").pack(side="right")

        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

    def _set_status(self, text):
        self.status.set(text)

    def _browse_local(self):
        p = filedialog.askopenfilename(title="Select source video", filetypes=[("Video", "*.mp4 *.mkv *.mov *.webm *.avi"), ("All", "*.*")])
        if p:
            self.source_path.set(p)
            self._set_status(f"Local video selected: {Path(p).name}")

    def _download(self):
        url = self.url_var.get().strip()
        if not is_url(url):
            messagebox.showinfo("Landing", "Enter a URL first.")
            return
        dest = Path(__file__).resolve().parents[1] / "downloads"
        self.download_btn.configure(state="disabled")
        self._set_status("Downloading...")
        res = self.format_var.get()
        self._run_thread(lambda: download_one(url, dest, res, self.ffmpeg_path,
                                             lambda m: self.after(0, lambda mm=m: self.dl_status.configure(text=mm))),
                         self._on_download)

    def _on_download(self, result, error):
        self.download_btn.configure(state="normal")
        if error:
            self._set_status(f"Download error: {error}")
            return
        info, source_path = result
        self.source_path.set(str(source_path))
        self._set_status(f"Downloaded: {Path(source_path).name}")

    def _search(self):
        name = self.movie_var.get().strip()
        if not name:
            messagebox.showinfo("Landing", "Enter a movie name.")
            return
        key = tmdb_api_key(self.cfg)
        if not key:
            messagebox.showinfo("Landing", "TMDB_API_KEY missing in .env/config.")
            return
        self._set_status("Searching TMDB...")
        self._run_thread(lambda: search_movies(name, key), self._on_search)

    def _on_search(self, result, error):
        if error:
            self._set_status(f"TMDB error: {error}")
            return
        self.search_results = result or []
        self.result_combo["values"] = [f"{r['title']} ({r['year']})" for r in self.search_results]
        if self.search_results:
            self.result_var.set(f"{self.search_results[0]['title']} ({self.search_results[0]['year']})")
        self._set_status(f"Found {len(self.search_results)} result(s).")

    def _fetch_details(self):
        if not self.search_results:
            messagebox.showinfo("Landing", "Search first.")
            return
        idx = self.result_combo.current()
        if idx < 0:
            idx = 0
        movie_id = self.search_results[idx]["id"]
        key = tmdb_api_key(self.cfg)
        self._set_status("Fetching details...")
        self._run_thread(lambda: movie_details(movie_id, key), self._on_details)

    def _on_details(self, result, error):
        if error:
            self._set_status(f"TMDB error: {error}")
            return
        self.movie_context = build_movie_context(result)
        self.synopsis.delete("1.0", "end")
        self.synopsis.insert("1.0", result.get("overview", ""))
        cast = result.get("cast", [])
        cast_text = ", ".join(f"{c['name']} as {c['character']}" for c in cast[:12])
        self.cast_label.config(text=f"Cast: {cast_text if cast_text else 'none'}")
        self._set_status(f"Loaded: {result.get('title')}")

    def _use_in_recap(self):
        path = self.source_path.get().strip()
        if not path or not Path(path).is_file():
            messagebox.showinfo("Landing", "Select/download a video first.")
            return
        self.on_source_ready(Path(path), self.movie_context)
        self._set_status("Sent to Recap.")

    def _run_thread(self, fn, done_cb):
        self._result = None
        self._error = None
        self._done_cb = done_cb

        def work():
            try:
                self._result = fn()
            except Exception as exc:
                self._error = exc

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def _poll(self):
        try:
            if self._thread is not None and not self._thread.is_alive():
                cb = self._done_cb
                if cb is not None:
                    cb(self._result, self._error)
                    self._done_cb = None
                self._thread = None
        except Exception:
            pass
        self.after(200, self._poll)
