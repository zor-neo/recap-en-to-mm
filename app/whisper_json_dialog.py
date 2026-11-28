"""Review and explicitly apply edits made to whisper_transcript.json."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from whisper_json_sync import (
    WhisperJsonEditError,
    WhisperJsonEditResult,
    WhisperJsonPreview,
    apply_whisper_json_edits_to_job,
    preview_whisper_json_edits,
)


class WhisperJsonEditDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        job_dir: Path,
        *,
        colors: dict[str, str] | None = None,
        on_applied: Callable[[WhisperJsonEditResult], None] | None = None,
    ) -> None:
        super().__init__(master)
        palette = colors or {}
        self.bg = palette.get("bg", "#0d0f14")
        self.panel = palette.get("panel", "#151922")
        self.fg = palette.get("fg", "#e7eaf0")
        self.muted = palette.get("muted", "#9da7b6")
        self.job_dir = Path(job_dir)
        self.on_applied = on_applied
        self.preview: WhisperJsonPreview | None = None

        self.title("Apply Whisper JSON Edits")
        self.configure(bg=self.bg)
        self.geometry("900x680")
        self.minsize(720, 560)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _event: self._close())
        self._build()
        self.grab_set()
        self.focus_set()
        self._preview()

    def _build(self) -> None:
        header = ttk.Frame(self, padding=(14, 12, 12, 4))
        header.pack(fill="x")
        ttk.Label(header, text="Whisper source text ပြင်ဆင်မှု စစ်ဆေးရန်").pack(side="left")
        ttk.Button(header, text="×", width=3, command=self._close).pack(side="right")

        instructions = ttk.Label(
            self,
            text=(
                "segments[].text နဲ့ Replace All လုပ်လျှင် matching segments[].words[].text ကိုပါ ပြင်နိုင်ပါတယ်။ "
                "IDs, segment/word timestamps နဲ့ အခြား fields ကို မပြောင်းပါနဲ့။ "
                "Top-level text ကို app ကပြန်ညှိပြီး source_title ကို မူရင်းအတိုင်းထိန်းမယ်။ baseline JSON ကို မပြင်ပါနဲ့။ "
                "Preview ကို ပြန်နှိပ်ပြီးနောက် Apply ကို အတည်ပြုပါ။"
            ),
            wraplength=850,
            justify="left",
        )
        instructions.pack(fill="x", padx=14, pady=(6, 10))

        self.preview_box = ttk.LabelFrame(self, text="Preview — changed Whisper segments", padding=7)
        self.preview_box.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.preview_box.rowconfigure(0, weight=1)
        self.preview_box.columnconfigure(0, weight=1)
        self.preview_text = tk.Text(
            self.preview_box,
            wrap="word",
            height=16,
            state="disabled",
            bg=self.panel,
            fg=self.fg,
            insertbackground=self.fg,
            relief="flat",
            padx=10,
            pady=8,
            font=("Segoe UI", 10),
        )
        self.preview_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(self.preview_box, orient="vertical", command=self.preview_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.preview_text.configure(yscrollcommand=scroll.set)

        actions = ttk.Frame(self, padding=(14, 0, 14, 12))
        actions.pack(fill="x")
        ttk.Button(actions, text="Refresh Preview", command=self._preview).pack(side="left")
        self.apply_button = ttk.Button(actions, text="Apply Whisper JSON Edits", command=self._apply, state="disabled")
        self.apply_button.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Close", command=self._close).pack(side="right")

    def _set_preview(self, content: str) -> None:
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", content)
        self.preview_text.configure(state="disabled")

    def _preview(self) -> None:
        try:
            self.preview = preview_whisper_json_edits(self.job_dir)
        except (WhisperJsonEditError, OSError) as exc:
            self.preview = None
            self.apply_button.configure(state="disabled")
            self._set_preview(f"Preview မရပါ။\n\n{exc}")
            return

        if not self.preview.changes:
            self.apply_button.configure(state="disabled")
            self._set_preview(
                "segments[].text အတွင်း အသုံးချရန် ပြောင်းလဲမှုမတွေ့ပါ။ Word text ကိုသာပြောင်းထားလျှင် sentence text ကိုလည်းပြင်ပါ။\n"
                "JSON ကို ပြင်ပြီး Save လုပ်ပါ၊ ထို့နောက် Refresh Preview ကိုနှိပ်ပါ။"
            )
            return

        lines = [
            f"ပြောင်းထားသော Whisper line: {len(self.preview.changes)} ခု",
            "",
        ]
        for change in self.preview.changes:
            timing = f" [{change.start:.2f}s–{change.end:.2f}s]" if change.start is not None and change.end is not None else ""
            timing_action = "မူရင်း word timing ကိုထိန်းမည်" if change.word_timing_preserved else "မူရင်း segment အတွင်း timing အသစ်တွက်မည်"
            lines.extend([
                f"Line {change.segment_index} · transcript ID {change.transcript_id}{timing}",
                f"Before: {change.old_text[:260]}",
                f"After:  {change.new_text[:260]}",
                f"Timing: {timing_action}",
                "",
            ])
        if self.preview.source_title_restored:
            lines.extend([
                "Ctrl+F2 က source_title ကိုလည်းပြောင်းထားသည်။ Apply ပြီးနောက် movie title ကိုမူရင်းအတိုင်းထားမည်။",
                "",
            ])
        lines.extend([
            "Apply သည့်အခါ app က top-level text နဲ့ whisper_transcript.txt ကို segments[].text အတိုင်း ပြန်ညှိမည်။",
            "Word text က edited sentence နဲ့ကိုက်လျှင် မူရင်း word timestamps ကိုထိန်းမည်။ မကိုက်လျှင် stale words ကိုဖယ်ပြီး segment start/end ကြား timing ပြန်တွက်မည်။",
            "Story Context / BGM / plan ကို ပြန်တည်ဆောက်မည်။ Translation checkpoint နဲ့ မပြောင်းသော TTS/video cache ကို ထိန်းသိမ်းမည်။",
            "နောက်ဆုံး audio mix၊ subtitle၊ overlay နဲ့ video mux ကို နောက် START / RESUME မှာ ပြန်လုပ်မည်။",
        ])
        self._set_preview("\n".join(lines))
        self.apply_button.configure(state="normal")

    def _apply(self) -> None:
        if self.preview is None or not self.preview.changes:
            return
        if not messagebox.askyesno(
            "Apply Whisper JSON Edits",
            f"Whisper source text ထဲက {len(self.preview.changes)} line ကို အတည်ပြုပြင်မလား?\n\n"
            "Backup လုပ်ပြီး cached plan/context/BGM ကိုသာ invalidate လုပ်မည်။\n"
            "ဘာသာပြန်ခြင်းနှင့် render ကို ကိုယ်တိုင် START / RESUME နှိပ်မှ ပြန်စမည်.",
            parent=self,
        ):
            return
        try:
            result = apply_whisper_json_edits_to_job(
                self.job_dir,
                expected_transcript_signature=self.preview.transcript_signature,
                expected_baseline_signature=self.preview.baseline_signature,
            )
        except (WhisperJsonEditError, OSError) as exc:
            self.preview = None
            self.apply_button.configure(state="disabled")
            self._set_preview(f"Apply မအောင်မြင်ပါ။\n\n{exc}\n\nJSON ကို စစ်ပြီး Refresh Preview ကိုနှိပ်ပါ။")
            return

        if self.on_applied:
            self.on_applied(result)
        messagebox.showinfo(
            "Apply Whisper JSON Edits",
            f"အောင်မြင်ပါပြီ။ {len(result.preview.changes)} Whisper line ကို ပြင်လိုက်သည်။\n\n"
            f"Backup: {result.backup_dir}\n\nနောက်တစ်ဆင့်: START / RESUME ကိုနှိပ်ပါ။",
            parent=self,
        )
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
