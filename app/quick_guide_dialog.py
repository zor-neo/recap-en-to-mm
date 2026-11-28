"""Short Burmese quick guide for Recap editing, voice, and job-file actions."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


_GUIDE = """အမြန်လမ်းညွှန် — ဘယ်ခလုတ်ကို ဘယ်အချိန်သုံးမလဲ

၁) Whisper ပြီးနောက် မူရင်းစာသား ပြင်ရန်
Job လုပ်နေသေးရင် STOP SAFELY နှိပ်ပြီး အလုပ်ရပ်မှ ဆက်လုပ်ပါ။ Open Whisper JSON ကိုနှိပ်ပါ။ Ctrl+F2 / Replace All က segments[].text, matching segments[].words[].text နဲ့ top-level text ကိုပြောင်းနိုင်ပါတယ်။ Segment ID/start/end နဲ့ word start/end timestamps ကို မပြောင်းပါနဲ့။ source_title ကို မူရင်းအတိုင်းထားပြီး baseline JSON ကို မပြင်ပါနဲ့။ Apply Whisper JSON Edits → Preview စစ်/အတည်ပြုပါ။ Word text က sentence နဲ့ကိုက်လျှင် word timing ထိန်းမယ်၊ မကိုက်လျှင် မူရင်း segment အတွင်း timing ပြန်တွက်မယ်။ Context/BGM/plan ပြန်လုပ်ပြီး translation ကို လိုအပ်သလို ပြန်စစ်မယ်။ ပြီးမှ START / RESUME ကို ကိုယ်တိုင်နှိပ်ပါ။

၂) ဘာသာပြန်ပြီးနောက် မြန်မာ JSON စာကြောင်းများ ပြင်ရန်
Job လုပ်နေသေးရင် STOP SAFELY နှိပ်ပြီး အလုပ်ရပ်မှ ပြင်ပါ။ Open Job Folder → timestamp_translations.json ကိုဖွင့်ပါ။ items[].translation ကိုသာ ပြင်ပါ၊ id/source_text/timestamp မပြောင်းပါနဲ့။ Save ပြီး အောက်ခြေ Apply Translation JSON Edits → Preview/confirm → START / RESUME လုပ်ပါ။

၃) လက်ရွေးစင် Burmese narration တစ်ကြောင်း ပြင်ရန်
Job လုပ်နေသေးရင် STOP SAFELY နှိပ်ပြီး အလုပ်ရပ်မှလုပ်ပါ။ အောက်ခြေ Text / Voice tools တန်းက Edit Text ကိုနှိပ်ပါ။ ပြင်မယ့် line ကိုရွေး၊ စာသားပြင်ပြီး Save → START / RESUME လုပ်ပါ။ မပြောင်းတဲ့ TTS/video parts တွေကို reuse လုပ်နိုင်ပါတယ်။

၄) Narrator အသံ သို့မဟုတ် အမြန်နှုန်း ပြင်ရန်
ဘယ်ဘက် Translation / Voice Settings အပိုင်းကိုကြည့်ပါ။ Narrator Voice မှာ my-MM = Edge TTS၊ gemini: နဲ့စတာ = Gemini TTS ဖြစ်ပါတယ်။ Narrator Speed မှာ အမြန်နှုန်းပြင်နိုင်ပါတယ်။ Gemini voice style သည် Gemini ကိုရွေးထားချိန်မှာသာ သက်ရောက်ပါတယ်။ အသံ/အမြန်နှုန်းပြောင်းလျှင် voice clips အသစ်များ ထုတ်ရနိုင်ပါတယ်။

၅) ဖိုင်တွေ ဘယ်မှာလဲ
အောက်ခြေ Open Job Folder ကိုနှိပ်ပါ။ whisper_transcript.json သည် မူရင်း Whisper စာသား၊ timestamp_translations.json သည် မူရင်းစာသားနှင့် ဘာသာပြန်ချက်များ၊ smart_sync_plan.json သည် render အတွက် plan ဖြစ်ပါတယ်။ Backup မလုပ်ဘဲ cache ဖိုင်များကို မဖျက်ပါနဲ့။

JSON ကို အရင်ဖွင့်ပြင်ပြီးမှ Apply ခလုတ်ကိုနှိပ်ပါ။ အတည်ပြုပြီးမှ START / RESUME ကိုနှိပ်ပါ။ ဒီလမ်းညွှန်ပိတ်ရန် ညာဘက်အပေါ်က × ကိုနှိပ်ပါ။"""


class QuickGuideDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, *, colors: dict[str, str] | None = None) -> None:
        super().__init__(master)
        palette = colors or {}
        bg = palette.get("bg", "#0d0f14")
        panel = palette.get("panel", "#151922")
        fg = palette.get("fg", "#e7eaf0")
        self.title("အမြန်လမ်းညွှန် | Quick Guide")
        self.configure(bg=bg)
        self.geometry("820x650")
        self.minsize(680, 540)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _event: self._close())

        header = ttk.Frame(self, padding=(14, 12, 12, 8))
        header.pack(fill="x")
        ttk.Label(header, text="Recap လုပ်ငန်းစဉ် — အမြန်လမ်းညွှန်").pack(side="left")
        ttk.Button(header, text="×", width=3, command=self._close).pack(side="right")

        body = ttk.Frame(self, padding=(14, 0, 14, 8))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        text = tk.Text(
            body, wrap="word", state="normal", bg=panel, fg=fg,
            insertbackground=fg, relief="flat", padx=14, pady=12,
            font=("Segoe UI", 11), spacing1=2, spacing3=5,
        )
        text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scroll.set)
        text.insert("1.0", _GUIDE)
        text.configure(state="disabled")

        ttk.Button(self, text="Close", command=self._close).pack(anchor="e", padx=14, pady=(0, 12))
        self.grab_set()
        self.focus_set()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
