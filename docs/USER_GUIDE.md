> **Expanded reference guide.** This detailed manual is retained from the previous README. For the current project overview, use [../README.md](../README.md). See [Architecture](ARCHITECTURE.md) and [Development Journal](DEVELOPMENT_JOURNAL.md) for implementation structure and progress. When behavior matters, the current source code is authoritative; some detailed notes may describe earlier UI iterations.

# Recap → Myanmar (+ Splitter)

**English၊ တရုတ်၊ ဟိန္ဒီ၊ ကိုရီးယား … ဘယ်ဘာသာနဲ့ ပြောထားတဲ့ recap / ဇာတ်လမ်းပြော video ကိုမဆို မြန်မာအသံနဲ့ ပြန်ထုတ်ပေးတဲ့ Windows tool**
Narrator only · Whisper + Gemini · Microsoft Edge TTS (Myanmar) · Smart Sync
**Splitter** tab — ရှည်တဲ့ video ကို မိနစ်အလိုက် အပိုင်းခွဲ (Ratio + blur နောက်ခံ၊ စာ၊ Part နံပါတ်)

> English: turns a recap/story video narrated in English, Chinese, Hindi, Korean … (detected by itself)
> into the same video narrated in Myanmar (Burmese). The Myanmar voice leads, and the picture of every
> line is re-timed to it ("Smart Sync"). A second tab, **Splitter**, cuts long videos into parts.
> See the [English section](#english) below.

---

## ဘာလုပ်ပေးလဲ

1. **နားထောင်** — video ထဲက အသံကို စက်ထဲမှာပဲ Whisper နဲ့ စာသားပြောင်းတယ်။ စကားလုံးတိုင်းရဲ့ အချိန်ကို ယူထားတယ်။
   - **Source language** = Auto-detect ဆိုရင် Whisper က ဘယ်ဘာသာလဲ အရင် နားထောင်ကြည့်တယ် (ပထမ ၈ မိနစ်)။ ကိုယ်တိုင်လည်း ရွေးလို့ရတယ်။
   - English ဆို `small.en` (~460 MB)၊ တခြားဘာသာဆို `medium` (~1.5 GB, multilingual) နဲ့ နားထောင်တယ်။ Model တွေကို ပထမဆုံးအကြိမ်ပဲ download လုပ်ရတယ်။
   - ဟိန္ဒီနဲ့ Urdu က အသံတူလို့ Auto-detect မှာ Urdu ထွက်ရင် ဟိန္ဒီအဖြစ် ရေးတယ်။
   - Story context memory ရပြီးနောက်၊ translation မစခင် BGM evaluator က transcript windows တွေရဲ့ mood/intensity ကို score လုပ်တယ်။ Program က metadata matrix ကနေ track ကိုရွေးတယ်။ Context မလုံလောက်ရင် music မထည့်ဘူး၊ သင့်တော်ရင် track တစ်ပုဒ်တည်းကို ဆက်သုံးနိုင်တယ်။
2. **အပိုင်းခွဲ** — စာကြောင်း၊ အပိုဒ်၊ အသံရပ်တဲ့နေရာတွေမှာ ခွဲပြီး အပိုင်းတိုင်းကို ၄.၂ စက္ကန့်လောက် (အများဆုံး ၅.၆ စက္ကန့်) ထားတယ်။ အပိုင်းများလေ ရုပ်နဲ့ အသံ ပိုကိုက်လေပါ။
3. **ဇာတ်လမ်း မှတ်ဉာဏ်** — Gemini က ဇာတ်လမ်းတစ်ခုလုံးကို အရင်ဖတ်ပြီး ဇာတ်ကောင်နာမည်၊ ဆက်နွယ်မှု၊ နေရာတွေကို မှတ်ထားတယ်။ ဒါကြောင့် နာမည်တွေ တစ်ပုဒ်လုံး တစ်မျိုးတည်း ဖြစ်တယ်။
4. **ဘာသာပြန်** — Gemini က တစ်ခါမှာ အပိုင်း ၄၀ စီ မြန်မာလို ပြန်တယ်။
   - ဇာတ်ကြောင်းပြောသူလို သဘာဝကျတဲ့ စကားပြောပုံစံနဲ့ ပြန်တယ်။
	   - User ပေးထားတဲ့ မူရင်း movie title ကို source စာသားထဲ ပါလာရင် အမည်နဲ့ စာလုံးပေါင်းမပြောင်းဘဲ မူရင်းဘာသာအတိုင်း ထားတယ်။ Translation validator နဲ့ audit က ပြောင်းသွားတဲ့ title ကို ပြန်စစ်/ပြန်မေးပြီး cached translation တွေကိုလည်း guard အောက်မှာ ပြန်စစ်တယ်။
	   - Movie genre တွေကို အသံထွက်အတိုင်း စာလုံးဖလှယ်မရေးဘဲ သဘာဝကျတဲ့ အတည်ပြုထားသော မြန်မာဝေါဟာရနဲ့ ဘာသာပြန်တယ်။ ဥပမာ `thriller` ကို `သည်းထိတ်ရင်ဖို` လို့ သုံးပြီး `သရိုင်လာ` လို့ မရေးဘူး။
	   - အကျဉ်းမချုပ်ဘူး၊ ချန်မထားဘူး။ အပိုင်းတစ်ခုရဲ့ အကြောင်းအရာကို ဘေးအပိုင်းထဲ မရွှေ့ဘူး။
	   - ပြန်ပြီးတိုင်း စစ်ဆေးတဲ့အဆင့် (audit) က ချန်ခဲ့တာ၊ နေရာလွဲတာ၊ ထပ်နေတာတွေကို ပြန်ပြင်တယ်။
	   - မြန်မာစာလုံးထဲ တခြားဘာသာ စာလုံး ညှပ်ဝင်လာရင် (ဥပမာ "ဧည့်ခန်း" နေရာမှာ "မիսခန်း") Gemini ကို ပြန်မေးတယ်။
	   - `opening\opening.mp4` (အသံမပါသော ၄ စက္ကန့်ရုပ်ပုံ) နဲ့ `opening\start_audio.mp3` ကို သီးခြားသုံးတယ်။ Source ဘာသာမရွေး AI က channel greeting/self-introduction၊ subscribe/follow promo နဲ့ ဇာတ်မစခင် filler ကို transcript အစပိုင်းမှာ ခွဲခြားဖယ်ရှားတယ်။ ရုပ်ရှင်မိတ်ဆက်စာကြောင်းတိုတစ်ကြောင်းကို ထိန်းထားပြီး အမှန်တကယ် ဇာတ်လမ်းစတင်သည့် ID မှစ၍ ဇာတ်လမ်းစကား/ရုပ်ကို မဖြတ်ဘူး။ GMR welcome အတွက် TTS ထပ်မထုတ်ဘူး။ MP3 ကို 24 kHz stereo PCM အဖြစ် တစ်ကြိမ်ပြင်ဆင်ပြီး ပြန်သုံးတယ်၊ အသံအတိုးအကျယ်/fade/duck ကို ထပ်မညှိဘူး—ပေါင်းစပ်အသံ peak ကိုသာ -1 dBFS မှာ safety limit လုပ်တယ်။ အဖွင့်ကိုဖယ်ပြီးနောက်ရှိ မူရင်းသဘာဝနားချိန်ကို ထိန်းတယ်—ဥပမာ 0.7 စက္ကန့်ရှိရင် ပထမ TTS က 4.7 စက္ကန့်မှာစပြီး အဖွင့်ရုပ်ရဲ့ နောက်ဆုံး frame ကို ထိုအချိန်အထိ ထိန်းထားတယ်။ MP3 က TTS အောက်မှာ ဆက်ကြားရပြီး AI ရွေးတဲ့ BGM က အနည်းဆုံး ၁၀ စက္ကန့် (MP3 အဆုံးပြီး ၁.၅ စက္ကန့် safety gap ရှိအောင်) မတိုင်ခင် မစဘူး။
5. **အသံထုတ်** — Edge TTS မြန်မာအသံ (Thiha ယောက်ျားသံ / Nilar မိန်းမသံ) နဲ့ ထုတ်တယ်။ "Short pauses" ဖွင့်ထားရင် Edge ထည့်တတ်တဲ့ အသံတိတ်ကို ဖြတ်လို့ စာကြောင်းကြားမှာ ~၀.၂၅ စက္ကန့်ပဲ နားတယ်။
   - TTS အားလုံးပြီးမှ စုထားတဲ့ narration ကို ဆက်တိုက်စစ်ပြီး စာကြောင်းတိုင်းရဲ့ opening burst ကို လိုအပ်မှသာ အနည်းငယ်လျှော့တယ်၊ ပြီးရင် PyLoudnorm နဲ့ dialogue loudness ကို master တစ်ခုလုံးအပေါ်ညှိတယ်။ Original TTS clips ကို မပြင်ဘဲ checkpoint ထားတယ်။
6. **Smart Sync** — မြန်မာအသံက အချိန်ကို ဦးဆောင်ပြီး ရုပ်က လိုက်ညှိတယ်။ အသေးစိတ်ကို [Smart Sync ဘယ်လိုအလုပ်လုပ်လဲ](#smart-sync-ဘယ်လိုအလုပ်လုပ်လဲ) မှာ ကြည့်ပါ။
7. **ဖြည့်စွက်** — Blur box (မူရင်း watermark/စာတန်းဖုံးဖို့)၊ Title၊ Logo၊ Extra text၊ Zoom၊ Flip တွေကို preview ပေါ်မှာ နေရာချပြီး ထည့်လို့ရတယ်။ Video အချိုး (**16:9 / 9:16 / 1:1 / Original**) ကိုလည်း ရွေးလို့ရတယ်။ `overlayPNG` ထဲက 16:9 သို့မဟုတ် 9:16 PNG ကို output frame orientation နဲ့ကိုက်အောင် အလိုအလျောက်ရွေးပြီး video အပြည့်မှာ 1% opacity နဲ့ brand image layer အဖြစ်ထည့်တယ်။ Square/Original frame တွေက ကျယ်/မြင့် orientation အလိုက်ရွေးပြီး canvas ကို crop-fit လုပ်တယ်။ **9:16** ရွေးထားရင် `GIF BG` မှာ `backgroundGIF` ဖိုလ်ဒါက lightweight **540×960** GIF နှစ်ခုထဲက တစ်ခုကိုရွေးနိုင်တယ်။ ရွေးထားတဲ့ GIF ကို video အဆုံးအထိ loop လုပ်ပြီး မူရင်းရုပ်ရဲ့ နောက်ခံ/letterbox နေရာမှာထားတယ်၊ preview မှာလည်း ပြတယ်။ `Crop to fill` သို့မဟုတ် မူရင်းဗီဒီယိုက 9:16 ဖြစ်လို့ ရုပ်က frame အပြည့်ဖြစ်နေတဲ့အခါ GIF နောက်ခံက မမြင်ရနိုင်ဘူး။

ထွက်လာတဲ့ video မှာ မူရင်း movie အသံ မပါဘူး။ `opening\start_audio.mp3` ရဲ့ user ပြင်ဆင်ပြီးသား fade ကို သီးခြား layer အဖြစ်စကတည်းက ထည့်ပြီး၊ လိုအပ်တဲ့ sample-rate conversion ပဲလုပ်တယ်။ Gain/fade/duck ကို ထပ်မညှိဘဲ ပေါင်းစပ်အသံ peak ကို -1 dBFS မှာပဲ ကာကွယ်တယ်။ AI ရွေးတဲ့ BGM က အဖွင့်အသံနဲ့ narrator မပြိုင်အောင် အနည်းဆုံး ၁၀ စက္ကန့်နောက်မှ စတယ်။ နောက်ပိုင်း story BGM က narration ရှိချိန် duck လုပ်ပြီး evaluator က `none` ရွေးထားတဲ့နေရာမှာ သီချင်းမထည့်ဘူး။

## လိုအပ်တာ

| | |
|---|---|
| Windows | 10 / 11 (64-bit) |
| Python | **3.12, 64-bit** — [python.org](https://www.python.org/downloads/) ကနေ သွင်းပါ။ "Add python.exe to PATH" နဲ့ "tcl/tk" ကို အမှန်ခြစ်ပါ |
| FFmpeg | `ffmpeg.exe` + `ffprobe.exe` — မရှိရင် `INSTALL_REQUIREMENTS.bat` က အလိုလို download လုပ်ပေးတယ် ([gyan.dev builds](https://www.gyan.dev/ffmpeg/builds/)) |
| TTS API key | Google Gemini key for direct TTS, or an OpenRouter API key as the alternative route |
| Internet | Google Gemini, OpenRouter (if selected), and Edge TTS |
| Audio mastering | FFmpeg plus `pyloudnorm` (installed with `INSTALL_REQUIREMENTS.bat`) |
| NVIDIA GPU | မဖြစ်မနေ မလိုဘူး။ ရှိရင် Whisper နဲ့ video render ပိုမြန်တယ် (NVENC)။ မရှိရင် CPU နဲ့ အလိုလို လုပ်တယ် |

## ထည့်သွင်းနည်း (တစ်ခါပဲ လုပ်ရ)

1. ဒီ repo ကို download လုပ်ပါ (**Code → Download ZIP** ပြီးရင် ဖြည်ပါ၊ သို့မဟုတ် `git clone`)။
2. Python 3.12 ကို သွင်းပါ (အပေါ်က ဇယားကို ကြည့်ပါ)။
3. **`INSTALL_REQUIREMENTS.bat`** ကို double-click နှိပ်ပါ။ အောက်ပါတွေကို သွင်းပေးပါမယ်:
   - Python package တွေ
   - Title စာရေးဖို့ လိုတဲ့ Chromium
   - **FFmpeg** — စက်ထဲမှာ မရှိရင် (~100 MB) download လုပ်ပြီး ဒီ folder ထဲက `ffmpeg\` ထဲ ထည့်ပေးပါမယ်။ PATH ထဲ (သို့) `C:\ffmpeg\bin\` မှာ ရှိပြီးသားဆိုရင် အဲ့ဒါကိုပဲ သုံးပါတယ်။
4. **`.env.example`** ကို **`.env`** လို့ copy ကူးပါ။ ပြီးရင် ဖွင့်ပြီး key ထည့်ပါ:
   ```ini
   GEMINI_API_KEY=ကိုယ့်_key
   ```
   Key တစ်ခုထက် ပိုရှိရင် (Google project တစ်ခုစီက key) ဒီလို ထည့်လို့ရပါတယ်။ တစ်ခုရဲ့ ကန့်သတ်ချက် ပြည့်ရင် နောက်တစ်ခုကို အလိုလို ပြောင်းသုံးပါတယ်။
   ```ini
   GEMINI_IMAGE_PROJECT_1_KEY=...
   GEMINI_IMAGE_PROJECT_2_KEY=...
   ```

### OpenRouter Gemini TTS alternative

To use OpenRouter's `google/gemini-3.8-flash-lite-tts` model instead of a Google Gemini API key, add an OpenRouter API key to `.env` as `OPENROUTER_API_KEY`. This must be an OpenRouter key; a Google `GEMINI_API_KEY` cannot authenticate to OpenRouter. Select a `gemini:...` narrator voice in the app. `GEMINI_TTS_PROVIDER=auto` uses direct Google Gemini when a Google key is configured, then OpenRouter when only an OpenRouter key is available. Set `GEMINI_TTS_PROVIDER=openrouter` to force the OpenRouter model even if a Google Gemini key is present. The model defaults to `google/gemini-3.8-flash-lite-tts` and returns PCM, which the app wraps and converts to the WAV format required by Smart Sync.

If every configured Google Gemini TTS key returns quota exhaustion (HTTP 429), a fallback card shows the error and offers **Continue with OpenRouter TTS**, **Continue with Edge-TTS**, or **Cancel and keep checkpoint**. Choosing either provider continues from the failed TTS segment; the completed transcript, translation, context reasoning, and successful audio segments are retained. The OpenRouter choice is disabled when no OpenRouter key is configured.

### Narration loudness and adaptive BGM

After TTS completes, a continuous onset-leveling pass checks each segment boundary in the **joined** narration. It only attenuates openings measured more than **3.5 dB** above the following speech, caps the correction at **1 dB**, and releases gradually; it does not independently normalize every short clip or reset compressor gain at sentence starts. PyLoudnorm then targets **−18 LUFS integrated dialogue** for the programme, with a **−1 dBTP** ceiling. These are initial streaming-distribution targets, not a YouTube-mandated LUFS setting.

After Whisper and the existing whole-story context-memory pass, the BGM evaluator uses the global story arc plus broad transcript windows (not individual sentences) and completes before translation. AI returns `music_allowed`, mood tags, and an intensity score; deterministic code maps those scores to the registered track metadata and writes the selected cue. It can choose `none`, may keep the same music when appropriate, and only switches for a meaningful story change. The mixer now targets about **−24 LUFS** for the bed before sidechain ducking under narration (2 dB louder than the previous target), uses gentle fades, and leaves a short transition gap when different tracks follow directly. The separate `voice_edge_tts.wav` is the normalized narration-only master; `voice_with_bgm.wav` is used for the final video only when at least one music cue is selected. `bgm1.mp3`–`bgm8.mp3` are registered in [`BGMs/bgm_library.json`](BGMs/bgm_library.json) in the prompt-bank order.

The registry stores prompt text/hash, file hash, audio measurements, mood/intensity/instrument tags, and review fields. Mood tags are prompt-derived until you audition and approve the files. Rights and commercial-use clearance, loop seams, and speech-masking quality remain **pending**; generated music is not automatically cleared for monetization. If a post-TTS stage fails, the raw TTS segment WAVs and separate post-processing checkpoints are retained for Resume.

> ⚠️ `.env` ထဲမှာ ကိုယ့် key ရှိလို့ ဘယ်သူ့ကိုမှ မပို့ပါနဲ့၊ GitHub ပေါ်လည်း မတင်ပါနဲ့ (`.gitignore` ထဲမှာ ထည့်ထားပြီးသားပါ)။

## သုံးနည်း

**`RUN.bat`** ကို double-click နှိပ်ပါ။ Window မှာ အကွက် ၃ ကွက် ပါပါတယ်။

| နေရာ | လုပ်ရမယ့်အရာ |
|---|---|
| အပေါ် | **Source Video → Browse** နဲ့ video ကို ရွေးပါ။ **Folder** နှိပ်ရင် folder ထဲက video တွေကို တစ်ခုပြီးတစ်ခု လုပ်ပါတယ် (ပြီးပြီးသား video တွေကို ကျော်ပါတယ်)။ **Gemini .env** မှာ `.env` ဖိုင်ကို ရွေးပါ (default က ဒီ folder ထဲက `.env`)။ **GMR opening** မှာ Auto / Always add / Replace (manual seconds) / Off ရွေးနိုင်တယ်။ **Save final to** — folder ရွေးထားရင် MP4 နဲ့ metadata sidecar တွေကို အဲ့ folder ထဲ ထည့်ပေးပါတယ်။ |
| ဘယ်ဘက် | **Source language** (Auto-detect / English / Chinese / Hindi / Korean / …)၊ **Edge TTS Voice** (`my-MM-ThihaNeural` / `my-MM-NilarNeural`) နဲ့ **Edge TTS Speed** (−50% … +100%) ကို ရွေးပါ။ အောက်က **Run Logs** မှာ အလုပ်လုပ်နေတာတွေ ပြပါတယ်။ |
| အလယ် | **Preview** — slider နဲ့ `◀ 5s` / `5s ▶` နဲ့ ကြည့်ချင်တဲ့ အချိန်ကို ရွှေ့ပြီး **Refresh Frame** နှိပ်ပါ။ Title၊ Logo၊ Extra text ကို ဆွဲရွှေ့ပြီး နေရာချလို့ရပါတယ်။ Blur box သို့မဟုတ် Logo GIF box ကို ဆွဲပြီး ဖန်တီးနိုင်ပါတယ်။ |
| ညာဘက် | **Production Tools** — Zoom (1.00–1.25×)၊ Flip (ဘယ်ညာ ပြောင်းပြန်)၊ Voice vol (50–300%)၊ Short pauses၊ **Ratio** (16:9 / 9:16 / 1:1 / Original) နဲ့ **Fill** (Blur background / Black bars / Crop to fill)၊ **+ Draw Blur Box** / **+Logo Gift Box** / Delete Selected၊ Title (စာ၊ အရွယ်)၊ Logo (ဖိုင်၊ အရွယ်၊ အလင်းဖောက်မှု)၊ Extra Text Box၊ **Review title, description & chapters**။ |
| အောက်ခြေ | **START / RESUME**, **STOP SAFELY**, **Open Job Folder**။ အောက်တန်း **Text / Voice tools** မှာ **Open Whisper JSON**, **Apply Whisper JSON Edits**, **Edit Text**, **Apply Translation JSON Edits** နဲ့ **Quick Guide** ရှိပါတယ်။ |

**ထွက်လာတဲ့ ဖိုင်:** `jobs\<video နာမည်>_<code>\edge_tts_smart_sync\final_edge_tts_smart_sync.mp4`

### GMR opening, chapter titles, and YouTube metadata

The supplied `opening\opening.mp4` is a silent **4.0-second** picture and `opening\start_audio.mp3` is a separate audio layer. In **Auto**, the AI classifies the early transcript in its source language: it removes high-confidence channel greetings, self-promos, subscription requests, and pre-story filler; preserves one concise movie introduction; and starts the storyline at the identified story ID. If the source starts directly with the plot or the decision is uncertain, no source speech is removed. Movie/story source windows retain their original timestamps, so removing an intro does not shift the selected film footage. The app does **not** synthesize a second GMR welcome. It prepares a reusable 24 kHz stereo PCM copy of the MP3, without gain/fade/duck automation; a −1 dBFS limiter acts only on summed peaks. The track starts at 0 and continues underneath retained intro/story narration. The measured natural source pause after a removed intro is preserved: for example, a **0.7s** gap means the first retained TTS starts at **4.7s**, with the opener's final frame held during the gap. AI-selected BGM is held until at least **10s**, and at least 1.5 seconds after the packaged MP3 ends. Duration checks prevent a truncated final mux; an unusually short picture is held on its final frame until the opening audio ends. **Always add** intentionally keeps all source lines. **Replace** is the explicit manual cut option. **Off** disables the opener.

After Whisper and story-context reasoning, the planner creates 5–8 chronological, spoiler-safe chapter titles when runtime permits. The video shows each short title in a bold cinematic typewriter reveal; the same final narration timestamps are written as YouTube chapter links in the description. After the first render, use **Open YouTube Prepare tab** to review the Burmese upload copy, chapter titles, hashtags, and thumbnail. Save, then press **START / RESUME** to update any edited on-screen chapter titles; completed TTS and Smart Sync clips are reused.

The job folder receives `youtube_metadata.json` and `youtube_upload_manifest.json`; they are copied beside the MP4 when **Save final to** is used. Open the separate **Prepare** tab to review/edit the Burmese public title and trailer-style description, generic hashtags, search tags, chapter titles, and thumbnail hook. After selecting a frame, editing the hook refreshes the thumbnail preview shortly after you stop typing. Burmese headline text is shaped through the same libass subtitle renderer used by the video pipeline. Official film names are excluded from public copy and checked before saving. Prepare samples five quality-ranked frames from the original movie (after any removed opening promo); you choose the story-relevant scene, then generate the fixed GMR graphic design or upload your own thumbnail. The generated JPEG is a 1280×720 16:9 image. Review audience, synthetic-media, rights and AI-disclosure choices there. The manifest defaults to **private**; the separate Publisher MCP preview is local, and upload is a separate action with an explicit confirmation. If publishing a copy outside `jobs\`, allow that folder via `YOUTUBE_ALLOWED_ROOTS` as described in `youtube_publisher\README.md`.

Job folder ထဲမှာ ကြည့်လို့ရတဲ့ ဖိုင်တွေ:
- `whisper_transcript.txt` — မူရင်းဘာသာ စာသား
- `timestamp_translations.json` — စာပိုင်းတိုင်းရဲ့ မူရင်း နဲ့ မြန်မာ
- `smart_sync_plan.json` — အချိန်ညှိထားတဲ့ plan
- `youtube_metadata.json` — final Burmese title/description, tags, chapter timestamps, and editable review fields
- `youtube_upload_manifest.json` — publisher-compatible private upload draft; the separate publisher still enforces all human review gates
- `youtube_metadata_draft.json` — cached AI chapter/metadata/opening decision used for safe planner resume
- `bgm_cue_plan.json` — story context + Whisper transcript ကနေ translation မတိုင်ခင် ဆုံးဖြတ်ထားတဲ့ music windows
- `edge_tts_smart_sync/voice_edge_tts.wav` — joined narration ပေါ်မှာသာ gentle EQ (70 Hz HPF, 280 Hz −0.7 dB, 3.6 kHz +0.5 dB, 10 kHz shelf +0.8 dB) → onset control → PyLoudnorm လုပ်ထားတဲ့ narration-only master။ TTS prompt နဲ့ မူရင်း segment WAV တွေကို မပြောင်းပါ။
- `edge_tts_smart_sync/voice_with_bgm.wav` — music ရွေးထားမှသာ ထွက်လာတဲ့ final audio mix
- `edge_tts_smart_sync/voice_normalization_checkpoint.json` / `edge_tts_smart_sync/bgm_mix_checkpoint.json` — audio stage resume checkpoints
- `run.log` — အလုပ်လုပ်သွားတဲ့ မှတ်တမ်း

## Splitter (ဗီဒီယို အပိုင်းခွဲ)

Window ထိပ်က **Splitter** tab ကို နှိပ်ပါ။ ရှည်တဲ့ video ကို မိနစ်အလိုက် အပိုင်းတွေ ခွဲပေးပါတယ် (TikTok / Reels / Facebook အတွက်)။

| | |
|---|---|
| **+ Videos / + Folder** | Video တစ်ခု (သို့) အများကြီး ထည့်ပါ။ အားလုံးကို setting တူတူနဲ့ တစ်ခုပြီးတစ်ခု ခွဲပါတယ်။ |
| **Save to** | ဗလာထားရင် video ဘေးက `<video နာမည်>_parts\` ထဲ သိမ်းပါတယ်။ Folder ရွေးထားရင် `<ရွေးထားတဲ့ folder>\<video နာမည်>_parts\` ထဲ။ ဖိုင်နာမည် `<video နာမည်>_part_01.mp4`, `_part_02.mp4` … |
| **Each part** | အပိုင်းတစ်ပိုင်း ဘယ်နှမိနစ်လဲ (0.5 … 60)။ နောက်ဆုံး အပိုင်းက အရမ်းတိုရင် (အပိုင်းအရှည်ရဲ့ ¼ နဲ့ 20 s အောက်) ရှေ့အပိုင်းထဲ ပေါင်းပါတယ်။ |
| **Smart cut** | ဖွင့်ထားရင် — အချိန်ပြည့်ချိန်မှာ စကားမဆုံးသေးရင် အများဆုံး **N စက္ကန့်** (default 20) အထိ စောင့်ပြီး စကားရပ်တဲ့နေရာ (စာကြောင်းဆုံး ဖြစ်နိုင်ခြေ အများဆုံး) မှာ ဖြတ်ပါတယ်။ ဥပမာ 3 မိနစ် ရွေးထားရင် 3:00 – 3:20 ကြားမှာ ဖြတ်ပါတယ်။ ပိတ်ထားရင် — 3:00 အတိ ဖြတ်ပါတယ်။ နောက်ခံ သီချင်း ရှိရင်လည်း စကားရပ်တာကို ရှာပါတယ်။ |
| **Check cuts** | ရွေးထားတဲ့ video ကို ဘယ်မှာ ဖြတ်မလဲ Parts ဇယားမှာ ကြိုကြည့်ဖို့။ |
| **Ratio / Fill** | **Original** = မူရင်းအတိုင်း။ **16:9 / 9:16 / 1:1** ဆိုရင် ကွက်လပ်ကို **Blur background** (နောက်ခံ ဝါးထားတဲ့ ပုံ) / Black bars / Crop to fill နဲ့ ဖြည့်ပါတယ်။ |
| **Text Box** | အပိုင်းတိုင်းမှာ ပေါ်မယ့် စာ (မြန်မာစာ ရပါတယ်)။ အရွယ်၊ Opacity၊ နောက်ခံ အမည်းကွက်။ Preview ပေါ်မှာ ဆွဲရွှေ့ပါ။ |
| **Part Number** | **Show** ကို ဖွင့်/ပိတ်ပါ။ `{n}` = 1, 2, 3 · `{mm}` = ၁, ၂, ၃ · `{total}` = အပိုင်း စုစုပေါင်း (`{mm}` သုံးရင် မြန်မာဂဏန်းနဲ့)။ ဥပမာ `Part {n}/{total}` → Part 2/5၊ `အပိုင်း {mm}/{total}` → အပိုင်း ၂/၅။ Preview ပေါ်မှာ ဆွဲရွှေ့ပါ။ |
| **START SPLIT / STOP** | STOP ပြီး ပြန် START ရင် ပြီးပြီးသား အပိုင်းတွေကို ချန်ပြီး ကျန်တာပဲ ဆက်လုပ်ပါတယ်။ Setting ပြောင်းရင် အပိုင်းတွေကို ပြန်လုပ်ပါတယ်။ |

အပိုင်းတိုင်းကို ပြန် encode လုပ်လို့ ဖြတ်တဲ့နေရာ အတိအကျ ဖြစ်ပါတယ် (NVIDIA GPU ရှိရင် NVENC နဲ့ မြန်ပါတယ် — 31 မိနစ် video ကို 9:16 + စာ + Part နံပါတ်နဲ့ 10 ပိုင်း ~4 မိနစ်)။

## Gemini TTS အသံ

**Narrator Voice** မှာ Edge (my-MM-Thiha / Nilar) အပြင် `gemini:Charon`, `gemini:Kore` … (ယောက်ျားသံ ၅ မျိုး၊ မိန်းမသံ ၅ မျိုး)
ရွေးလို့ရပါတယ်။ ဘာသာပြန်တဲ့ `.env` ထဲက key တွေကိုပဲ သုံးပါတယ်။
- စာကြောင်းတိုင်းကို တစ်ခါစီ မေးရတာမို့ request တိုင်းမှာ "narrator တစ်ယောက်တည်း — အသံ၊ အသက်၊ pitch၊ အမြန်နှုန်း
  တစ်ကားလုံး မပြောင်းရ၊ dialogue လည်း အဲ့ narrator ပဲ ဖတ်" ဆိုတဲ့ ညွှန်ကြားချက် အတူတူကို ထည့်ပေးပါတယ် (တစ်ကားလုံး
  အသံမပြောင်းအောင်)။
- **Gemini voice style** အကွက်မှာ ပြောပုံ (ဥပမာ calm storyteller) ရေးလို့ရပါတယ် — အသံကိုယ်တိုင်တော့ မပြောင်းပါ။
- Key တစ်ခုရဲ့ ဒီနေ့ quota ကုန်ရင် နောက် key ကို ပြောင်းသုံးပါတယ်။ အကုန်ကုန်ရင် ရပ်ပြီး ပြီးသားစာကြောင်းတွေ သိမ်းထားလို့
  မနက် START/RESUME နှိပ်ရင် ကျန်တာပဲ ဆက်လုပ်ပါတယ်။ VPN လိုပါတယ် (Gemini က မြန်မာကနေ တိုက်ရိုက် မရ)။

## စာတန်း (Narration Subtitle) နဲ့ Video quality

**Narration Subtitle** (ညာဘက် Production Tools အောက်ဆုံး) — အသံပြောနေတဲ့ မြန်မာစာကို video ပေါ်မှာ စာတန်းအဖြစ် ထည့်ပေးပါတယ်။
- Font (စက်ထဲမှာ ရှိတဲ့ မြန်မာ font တွေ)၊ အရွယ်၊ Bold၊ စာလုံးအရောင်၊ အနားကွပ် (Outline)၊ အရိပ်၊ နောက်ခံ box အရောင် / opacity၊ အကျယ်
  ရွေးလို့ရပါတယ်။ Preview ပေါ်မှာ ဆွဲရွှေ့ပြီး နေရာ ချထားပါ။
- စာတန်းတစ်ကတ်ကို အများဆုံး ၂ ကြောင်းထားပြီး ပုံမှန်အားဖြင့် ၃ စက္ကန့်ခန့်ကို ပျော့ပျောင်းတဲ့ pace အဖြစ် ရည်မှန်းပါတယ်။ ဖြတ်တဲ့နေရာကို အချိန်နဲ့မဟုတ်ဘဲ မြန်မာဝါကျ/စကားစုအဆုံးမှာ ရွေးပါတယ်။ စာတိုအပိုဒ်တွေကို ပေါင်းနိုင်ပြီး ရှည်တဲ့စကားစုကို ဖတ်ရလွယ်တဲ့ phrase boundary မှာသာ ခွဲပါတယ်။ မခွဲသင့်တဲ့ ရှည်လွန်းတဲ့စကားစုဆိုရင် ဖြတ်မယ့်အစား စာလုံးအရွယ်ကို အလိုအလျောက်လျှော့ပြီး ၂ ကြောင်းအတွင်း ထည့်ပေးပါတယ်။ Font size/width setting ကဖြတ်တဲ့နေရာကို မပြောင်းပါဘူး။ ကွင်းထဲက English (ဥပမာ "(Zombie)") ကို မပြပါ။
- SRT ဖိုင်ကိုလည်း ထုတ်ပေးပါတယ် — `SRT_for_upload\` folder ထဲမှာ (video ဘေးမှာ မထားပါ၊ နာမည်တူ .srt ရှိရင် VLC / PotPlayer က
  စာတန်း ၂ ထပ် ပြလို့ပါ)။ Subtitle ပိတ်ထားလည်း SRT ထုတ်ပေးပါတယ် (upload လုပ်ဖို့)။

**Quality** (Ratio အောက်) — စက်နိမ့်ရင် video ထုတ်တာ အရမ်းကြာတဲ့ ပြဿနာအတွက်:

| Quality | ဘာလဲ | 20 စက္ကန့် video (CPU, NVIDIA မပါ) |
|---|---|---|
| 1080p — best | အရင်အတိုင်း | ~52 စက္ကန့် |
| 720p — faster | Facebook Reel / TikTok အတွက် လုံလောက် | ~9 စက္ကန့် (~၅.၆ ဆ မြန်) |
| 480p — fastest | စက်နိမ့်အတွက် (ဖုန်းမှာ နည်းနည်း ဝါး) | ~3.6 စက္ကန့် (~၁၄ ဆ မြန်) |

Title / Logo / စာ / စာတန်း အရွယ်တွေကို frame နဲ့ အချိုးကျ လျှော့ပေးလို့ ဘယ် quality မှာမဆို ပုံစံတူပါတယ်။ Quality ပြောင်းရင် video
အပိုင်းတွေပဲ ပြန်လုပ်ပြီး ဘာသာပြန်တာ / အသံ ပြန်မလုပ်ပါ။ Splitter tab မှာလည်း Quality ရွေးလို့ရပါတယ်။

## Smart Sync ဘယ်လိုအလုပ်လုပ်လဲ

- **ရုပ်ကို အပိုင်းခွဲ** — စာပိုင်းတိုင်းက မူရင်း video ရဲ့ ရုပ်တစ်ပိုင်းကို ပိုင်တယ်။ စာပိုင်း ၂ ခုကြားက အသံတိတ်နေရာကို အလယ်ကနေ ခွဲပြီး ဘေးက စာပိုင်း ၂ ခုကို ဝေပေးတယ်။ Video ရဲ့ ပထမ frame ကနေ နောက်ဆုံး frame အထိ ဘာမှ မကျန်ပါဘူး (V2 full coverage)။
- **အရှည်ကို အသံနဲ့ ညှိ** — ရုပ်တစ်ပိုင်းစီကို မြန်မာအသံ အရှည်အတိုင်း ဖြစ်အောင် နှေးတာ / မြန်တာ (`setpts`) လုပ်တယ်။
- **အမြန်ဆုံး ၁.၂၅ ဆ** — ရုပ်ကို ၁.၂၅ ဆထက် ပိုမမြန်စေဘူး (`max_video_speed`)။ အသံက ဒီထက်တိုနေသေးရင် အဲ့အပိုင်းရဲ့ နောက်ဆုံးက ရုပ်နည်းနည်းကို ဖြတ်တယ်။ အသံက ပိုရှည်ရင် ရုပ်ကို နှေးပေးတယ်။
- **Frame ကို တွဲတွက်** — အပိုင်းတိုင်းရဲ့ frame အရေအတွက်ကို အသံရဲ့ စုစုပေါင်း အချိန်နဲ့ တွက်တယ် (30 fps)။ အပိုင်း ရာနဲ့ချီ ရှိနေတောင် ရုပ်နဲ့ အသံ frame တစ်ဝက်ထက် ပိုမကွာဘူး။ အဆုံးမှာ log က `SYNC OK: picture=… narration=… diff=…` လို့ ပြပါတယ်။
- **ပုံစံ (Ratio / Fill)** — NVIDIA ရှိရင် NVENC၊ မရှိရင် libx264 နဲ့ ထုတ်တယ်။

  | Ratio | Video အရွယ် |
  |---|---|
  | 16:9 (default) | 1920×1080 |
  | 9:16 (TikTok / Reels / Shorts) | 1080×1920 |
  | 1:1 | 1080×1080 |
  | Original | မူရင်း video ရဲ့ ပုံစံအတိုင်း (အရှည်ဘက် အများဆုံး 1920) |

  မူရင်းနဲ့ ပုံစံမတူရင် (ဥပမာ 16:9 video ကို 9:16 လုပ်ရင်) **Fill** နဲ့ ရွေးပါ:
  - **Blur background** — ပုံတစ်ခုလုံး မြင်ရပြီး ဘေးကွက်လပ်မှာ အဲ့ပုံကိုပဲ ဝါးပြီး ဖြည့်တယ်။
  - **Black bars** — ဘေးကွက်လပ်ကို အမည်းနဲ့ ဖြည့်တယ်။
  - **Crop to fill** — ပုံကို ချဲ့ပြီး frame ပြည့်အောင် လုပ်တယ်။ ဘေးက ပိုတဲ့အပိုင်းကို ဖြတ်တယ်။

  Zoom / Flip နဲ့ Title၊ Logo၊ Blur box တွေက ရွေးထားတဲ့ Ratio အတိုင်း ထွက်ပြီး preview မှာလည်း ဒီအတိုင်း ပြတယ်။

## Gemini key နဲ့ ကန့်သတ်ချက်

- Gemini ကို **ဘာသာပြန်ဖို့ပဲ** သုံးတယ်။ English ကို စာသားပြောင်းတာက စက်ထဲမှာ Whisper နဲ့ လုပ်တယ်။
- အခမဲ့ key မှာ တစ်ရက်ကို သုံးလို့ရတဲ့ အကြိမ်ရေ ကန့်သတ်ထားတယ် (Google project တစ်ခုချင်းစီ အလိုက်)။ ပြည့်ရင်:
  - နောက် key ကို အလိုလို ပြောင်းတယ်။
  - Key တွေ အကုန်ပြည့်ရင် နောက် model ကို ပြောင်းတယ် (`gemini-3.5-flash → 3.5-flash-lite → 3.6-flash → 3.7-flash → 3.1-flash-lite`)။
  - အကုန်ပြည့်သွားရင် ရပ်သွားပေမဲ့ ပြီးသမျှ မပျောက်ဘူး။ နောက်နေ့ (သို့) key အသစ်ထည့်ပြီး **START / RESUME** နှိပ်ရင် ရပ်ခဲ့တဲ့နေရာကနေ ဆက်တယ်။
- Gemini ကို VPN / proxy နဲ့မှ သုံးလို့ရတဲ့ စက်ဆိုရင် `.env` ထဲမှာ `GEMINI_PROXY=http://127.0.0.1:10808` (ကိုယ့် proxy လိပ်စာ) ထည့်ပါ။ `127.0.0.1:10808` (v2rayN) ဖွင့်ထားရင် အလိုလို သုံးပါတယ်။ အမြဲ တိုက်ရိုက်ပဲ သုံးချင်ရင် `GEMINI_PROXY=none` ထည့်ပါ။ Edge TTS ကတော့ proxy မသုံးဘဲ တိုက်ရိုက် အရင်စမ်းပါတယ်။

## အဆင့်မြင့် ပြင်ဆင်ချက် (`config.json`)

Tool ဖွင့်ပြီး START နှိပ်လိုက်ရင် `config.json` ကို အလိုလို ဖန်တီးပေးပါတယ် (UI မှာ ရွေးထားတာတွေ သိမ်းဖို့ပါ)။ လိုမှပဲ ပြင်ပါ:

| Key | Default | အဓိပ္ပာယ် |
|---|---|---|
| `ffmpeg_path`, `ffprobe_path` | (အလိုလို ရှာ) | FFmpeg ဖိုင် လမ်းကြောင်း |
| `python_path` | (အလိုလို ရှာ) | `RUN.bat` သုံးမယ့် Python |
| `max_video_speed` | `1.25` | ရုပ်ကို မြန်စေနိုင်တဲ့ အများဆုံး ဆ |
| `translation_batch_max_items` | `40` | Gemini တစ်ခါမေးရင် ပါမယ့် စာပိုင်းအရေအတွက် |
| `atomic_target_duration`, `atomic_max_duration` | `4.2`, `5.6` | စာပိုင်းတစ်ပိုင်းရဲ့ အရှည် (စက္ကန့်) |
| `translation_audit` | `true` | ပြန်ပြီးတိုင်း စစ်ဆေးတဲ့ အဆင့် |
| `title_font_path` | `C:\Windows\Fonts\mmrtext.ttf` | Title / Extra text ဖောင့် |
| `overlay_blur_strength` | `18` | Blur box ရဲ့ ဝါးအား |
| `whisper_model_other` | `medium` | English မဟုတ်တဲ့ ဘာသာအတွက် Whisper model (NVIDIA GPU မရှိတဲ့ စက်မှာ `small` က ပိုမြန်တယ်) |

## စာကြောင်း ခွဲပုံ

English စာကို **စာကြောင်း (sentence) တစ်ကြောင်းချင်း** ခွဲပြီး ဘာသာပြန်ပါတယ် (VoxCPM recap လိုပါပဲ)။ စာကြောင်း တစ်ဝက်ကနေ မဖြတ်တော့လို့ Gemini က စာကြောင်းတစ်ကြောင်းကို နှစ်ခါ မပြောတော့ပါဘူး။ စာကြောင်းရှည်ရင် ကော်မာ (သို့) အသက်ရှူတဲ့ နေရာမှာ ဖြတ်ပါတယ် (အများဆုံး ၂၄ စက္ကန့်)။ Version အဟောင်းနဲ့ ဘာသာပြန်ပြီးသား job ကို resume လုပ်ရင်တော့ ဖြတ်ပုံဟောင်း (၄–၆ စက္ကန့်) နဲ့ပဲ ဆက်လုပ်ပါတယ် — ဘာသာပြန်ပြီးသားနဲ့ အသံတွေ မပျက်အောင်ပါ။

## စာသား ပြင်နည်း (Source / Narration / Text)

### ၁။ Whisper ပြီးနောက် မူရင်းစာသား ပြင်ရန် (Whisper JSON)

Job လုပ်နေသေးရင် **STOP SAFELY** နှိပ်ပြီး ရပ်မှ ပြင်ပါ။ **Open Whisper JSON** ကိုနှိပ်ပြီး `whisper_transcript.json` ကို အပြင် editor နဲ့ဖွင့်ပါ။ `segments[].text` ကိုပြင်ပါ။ Ctrl+F2 / Replace All က `segments[].words[].text` နဲ့ top-level `text` ကိုပါ ပြောင်းထားရင် Apply လက်ခံပါတယ်။ Segment ID/start/end နဲ့ word start/end timestamp တို့ကို မပြောင်းပါနှင့်။ `source_title` ကို app က baseline ထဲက မူရင်းအတိုင်းပြန်ထားပြီး `whisper_transcript_edit_baseline.json` ကို မပြင်ပါနဲ့။ Save ပြီး **Apply Whisper JSON Edits** ကိုနှိပ်ကာ Preview စစ်ပြီး အတည်ပြုပါ။ Top-level `text` နဲ့ `whisper_transcript.txt` ကို app က segments စာသားအတိုင်း ပြန်ညှိပေးပါတယ်။

Apply လုပ်တဲ့အခါ မူရင်း file တွေကို job folder ထဲက `whisper_json_edit_backups` မှာ backup ထားပါတယ်။ Edited word text တွေက segment sentence နဲ့ကိုက်ညီရင် မူရင်း word timestamps ကိုထိန်းပါတယ်။ မကိုက်ညီရင် အဟောင်း word timing ကိုဖယ်ပြီး မူရင်း segment `start/end` အတွင်းမှာ timing ပြန်တွက်ပါတယ်။ Story Context၊ BGM နဲ့ plan ပြန်တည်ဆောက်ပြီး Whisper ကို ပြန်မလုပ်ပါ။ Translation JSON ကို ထိန်းထားကာ source text မပြောင်းတဲ့ prefix ကို ပြန်သုံးနိုင်ပြီး ပထမပြောင်းသည့် source batch နောက်ပိုင်းကို လိုအပ်သလို ပြန်ဘာသာပြန်ပါတယ်။ မပြောင်းတဲ့ TTS/video parts တွေကို fingerprint ကိုက်ညီရင် ပြန်သုံးနိုင်ပါတယ်။ အသံ mix၊ subtitle၊ overlay နဲ့ final mux ကတော့ တစ်ကားလုံး ပြန်လုပ်ပါတယ်။

### ၂။ ဘာသာပြန်ပြီးနောက် မြန်မာ JSON ကို ပြင်ရန်

Render လုပ်နေသေးရင် **STOP SAFELY** နှိပ်ပြီး ရပ်မှ ပြင်ပါ။ `Open Job Folder` ကနေ `timestamp_translations.json` ကိုဖွင့်ပြီး `items[].translation` ကိုသာ ပြင်ပါ။ `id`, `source_text` နဲ့ timestamp မပြောင်းပါနဲ့။ Save ပြီး **Apply Translation JSON Edits** ကိုနှိပ်ပါ၊ preview/confirm ပြီးမှ **START / RESUME** လုပ်ပါ။ ပြောင်းထားတဲ့ မြန်မာ narration အတွက် TTS ပြန်ထုတ်ပြီး ကျန်အသံ/ဗီဒီယို parts တွေကို fingerprint ကိုက်ညီရင် ပြန်သုံးပါတယ်။

### ၃။ လက်ရွေးစင် narration line ကို ပြင်ရန် (Edit Text)

ဘာသာပြန်ပြီးသွားရင် job ရပ်နေချိန် **Edit Text** နှိပ်ပြီး စာကြောင်းတိုင်းရဲ့ English မူရင်းနဲ့ မြန်မာ narration ကို ဘေးချင်းယှဉ် ကြည့်ပြီး ပြင်လို့ရပါတယ်။
- **Prev / Next / Go** — စာကြောင်း ရွှေ့ကြည့်ပါ။ **Next problem** — English စာလုံး၊ တခြားဘာသာ စာလုံး ရောနေတဲ့ စာကြောင်းကို ရှာပေးပါတယ်။
- ပြင်ပြီး **Save** နှိပ်ပါ → **START / RESUME** နှိပ်ရင် ပြင်ထားတဲ့ စာကြောင်းကိုပဲ အသံ အသစ်ထုတ်ပြီး ကျန်တာ ပြန်သုံးပါတယ်။
- Render လုပ်နေရင်း စာကြောင်းတစ်ကြောင်း အသံထွက်မလာလို့ ရပ်သွားရင် (ဥပမာ English နဲ့ မြန်မာ ရောနေလို့) ဘယ်စာကြောင်းမှာ ရပ်လဲ ပြပြီး Edit Text ကို အဲ့စာကြောင်းမှာ ဖွင့်ပေးပါတယ်။

`timestamp_translations.json` ကို အပြင်ကနေ အများကြီးပြင်တဲ့အခါ **items[].translation** ကိုပဲ ပြင်ပါ။ ID/source mapping ကို app စစ်ဆေးပြီး backup/preview ပြီးမှ apply လုပ်ပါတယ်။

## ပြဿနာ ဖြေရှင်းနည်း

| တွေ့ရတာ | လုပ်ရမယ့်အရာ |
|---|---|
| `Python with the required packages was not found` | `INSTALL_REQUIREMENTS.bat` ကို ပြန် run ပါ။ Python 3.12 ကို PATH ထဲ ထည့်ထားဖို့ လိုပါတယ်။ |
| `Gemini API key မတွေ့ပါ` | `.env` ရှိမရှိ၊ `GEMINI_API_KEY=` နောက်မှာ key ပါမပါ စစ်ပါ။ UI ရဲ့ **Gemini .env** မှာ မှန်ကန်တဲ့ ဖိုင်ကို ရွေးပါ။ |
| `key pool exhausted` / 429 | ဒီနေ့ ကန့်သတ်ချက် ပြည့်သွားလို့ပါ။ Key ထပ်ထည့်ပါ (သို့) နောက်နေ့ **START / RESUME** နှိပ်ပါ။ |
| `open() got an unexpected keyword argument 'metadata_errors'` | `av` version အသစ် (19) ကြောင့်ပါ။ Repo အသစ်ကို ပြန် download လုပ်ပြီး `INSTALL_REQUIREMENTS.bat` ကို ပြန် run ပါ (`av==18.0.0` ကို သွင်းပေးပါမယ်)။ |
| Log မှာ `GPU Whisper failed … using the CPU instead` | NVIDIA GPU ရှိပေမဲ့ CUDA 12 library (cuBLAS/cuDNN) မရှိလို့ CPU နဲ့ ဆက်လုပ်တာပါ။ အလုပ်ပြီးပါတယ်၊ နည်းနည်းပဲ ပိုကြာပါတယ်။ |
| `You are sending unauthenticated requests to the HF Hub. Please set a HF_TOKEN…` ပြပြီး ရပ်နေသလို ဖြစ်နေတယ် | HF token **မလိုပါဘူး**။ Warning သက်သက်ပါ။ ပထမဆုံးအကြိမ်မှာ Whisper model (English ~460 MB၊ တခြားဘာသာ ~1.5 GB) ကို download လုပ်နေတာပါ။ Log မှာ `⬇️ Whisper model: … MB downloaded` လို့ ၅ စက္ကန့်တစ်ခါ ပြပါတယ်။ တစ်ခါပဲ download လုပ်ရပါတယ်။ huggingface.co မဖွင့်ရတဲ့ စက်ဆိုရင် VPN သုံးပါ (သို့) `.env` ထဲမှာ `HF_ENDPOINT=https://hf-mirror.com` ထည့်ပါ။ |
| Edge TTS `NoAudioReceived` | Internet ကို စစ်ပါ။ Tool က တိုက်ရိုက် ၂ ကြိမ်၊ system proxy နဲ့ ၂ ကြိမ် ပြန်စမ်းပါတယ်။ English စာလုံး ရောနေတဲ့ စာကြောင်းဆိုရင် English စာလုံးတွေ ချန်ပြီး တစ်ခါ ထပ်စမ်းပါတယ်။ |
| `403, message='Invalid response status'` (`WSServerHandshakeError`) | Microsoft ရဲ့ အသံ service က ချိတ်ဆက်မှုကို ငြင်းတာပါ — VPN / proxy server တော်တော်များများကို ငြင်းပါတယ်။ **VPN ဖွင့်ထားရင် ပိတ်ပါ** (သို့) server ပြောင်းပါ။ ကွန်ပျူတာ နာရီ/Time zone ကို Settings → Time & language → Set time automatically နဲ့ မှန်အောင်ထားပါ။ မရသေးရင် `INSTALL_REQUIREMENTS.bat` ကို ပြန် run ပါ (edge-tts ကို update လုပ်ပါတယ်)။ ပြီးရင် **START / RESUME**။ VPN မပါရင် မရတဲ့ network ဆိုရင် `.env` ထဲမှာ `EDGE_TTS_PROXY=http://127.0.0.1:<port>` ထည့်ပါ။ |
| `Whisper က … စကားကို ကောင်းကောင်း မကြားရပါဘူး` (သို့) `whisper_transcript.txt` ထဲမှာ "I'm not going to do it." လို စာကြောင်း တူတူတွေ ထပ်ခါထပ်ခါ ရေးထားတယ် | Whisper က ဘာသာ မှားပြီး နားထောင်နေတာပါ (ဥပမာ ဟိန္ဒီ video ကို English လို)။ **Source language** မှာ မှန်တဲ့ ဘာသာကို ရွေးပြီး (သို့) Auto-detect နဲ့ **START / RESUME** ပြန်နှိပ်ပါ။ ဘာသာ မှန်ပါလျက် ဒီ error တက်ရင် `whisper_transcript.txt` ကို စစ်ပါ (သီချင်း / ဆူညံသံ များတာ ဖြစ်နိုင်ပါတယ်)။ ဘာသာပြန်မစခင် ရပ်တာမို့ Gemini quota မကုန်ပါဘူး။ |
| `The video already speaks Burmese` | Auto-detect က မြန်မာစကားလို့ ကြားတာပါ။ မှားရင် Source language မှာ ရွေးပါ။ |
| Gemini `User location is not supported for the API use` | Gemini က ကိုယ့် internet (VPN server) ရဲ့ နိုင်ငံကို လက်မခံတာပါ။ VPN server (နိုင်ငံ) ပြောင်းပြီး **START / RESUME** ပြန်နှိပ်ပါ။ |
| `Edge TTS FAILED at segment 123` | အဲ့စာကြောင်းမှာ အသံ မထွက်လို့ ရပ်တာပါ။ **Yes** နှိပ်ရင် Edit Text ပွင့်လာပါမယ် — မြန်မာလို ပြင်ပြီး Save → **START / RESUME**။ |
| `Gemini JSON response failed after 3 attempts` | Gemini ရဲ့ အဖြေ ပျက်နေတာပါ။ **START / RESUME** ပြန်နှိပ်ရင် ဆက်လုပ်ပါတယ်။ (Story context အဆင့်မှာဆိုရင် အခု version က အဲ့အပိုင်းကို ချန်ပြီး ဆက်သွားလို့ မရပ်တော့ပါ။) |
| `[WinError 2] The system cannot find the file specified` (သို့) `ffmpeg.exe မတွေ့ပါ` (Preview မှာ `00:00 / 00:00`) | FFmpeg မရှိလို့ပါ။ `INSTALL_REQUIREMENTS.bat` ကို ပြန် run ပါ (FFmpeg ကို `ffmpeg\` ထဲ ထည့်ပေးပါမယ်)။ (သို့) gyan.dev ကနေ download လုပ်ပြီး `ffmpeg.exe`၊ `ffprobe.exe` ကို `RUN.bat` ဘေးက `ffmpeg` folder ထဲ ထည့်ပါ။ |
| Title မြန်မာစာ မပေါ်ဘူး | `py -3.12 -m playwright install chromium` ကို run ပါ။ ဖောင့်ကို `RECAP_MM_FONT` (environment variable) (သို့) `title_font_path` နဲ့ ပြောင်းလို့ရပါတယ်။ |
| Log မှာ `⚠️ ID 00012: removed letters of another script` | Gemini က မြန်မာစာထဲ တခြားဘာသာ စာလုံး ထည့်ခဲ့လို့ ဖယ်ထားတာပါ။ အဲ့စာကြောင်းကို `timestamp_translations.json` ထဲမှာ ကြည့်ပါ။ |

## Folder ဖွဲ့စည်းပုံ

```
RUN.bat                    UI ဖွင့်ဖို့
INSTALL_REQUIREMENTS.bat   Python package + Chromium သွင်းဖို့
.env.example               Gemini key ပုံစံ (.env လို့ copy ကူးပါ)
requirements.txt
app/
  controller.py            UI (tkinter): preview၊ overlay၊ job တွေ စီမံတာ
  planner_worker.py        အဆင့် ၁: Whisper → story context → ဘာသာပြန် → Smart Sync plan
  recap_planner.py         Planner (စာပိုင်းခွဲ၊ Gemini prompt၊ audit၊ ID စစ်တာ)
  render_worker.py         အဆင့် ၂: Edge TTS → Smart Sync render
  core.py                  Edge TTS, Short pauses, Smart Sync, overlay, mux
  preview_tools.py         Preview frame / logo
  splitter.py              Splitter: ဘယ်မှာ ဖြတ်မလဲ (smart cut)၊ အပိုင်း render
  splitter_tab.py          Splitter tab UI
  subtitle_png.py          Narration subtitle: Chromium နဲ့ စာတန်းပုံ (PNG) ထုတ်၊ အချိန်ကိုက်၊ SRT
  subtitle_fonts.py        စက်ထဲက မြန်မာ font စာရင်း
  recap_subtitles.py       Narration Subtitle UI (font / အရောင် / box …)
  gemini_tts.py            Gemini TTS narrator (တစ်ကားလုံး narrator တစ်ယောက်တည်း)
  launch.ps1               Python ရှာပြီး UI ဖွင့်တာ
recap_runtime/services/
  whisper_service.py       faster-whisper (GPU / CPU)
  ai_service.py            Gemini client (proxy option)
services/
  text_overlay_service.py  မြန်မာ title စာကို Chromium နဲ့ ပုံထုတ်တာ
tests/                     python -m unittest discover -s tests
```

## Test

```bat
py -3.12 -m unittest discover -s tests
```
Internet မလိုပါဘူး။ Gemini ကို အတုနဲ့ အစားထိုး စမ်းပါတယ်။

## သတိပြုရန်

- Edge TTS က Microsoft ရဲ့ online ဝန်ဆောင်မှုပါ။ Gemini ကတော့ Google ရဲ့ API ပါ။ သူတို့ရဲ့ စည်းကမ်းချက်တွေကို လိုက်နာပါ။
- သုံးမယ့် video ရဲ့ မူပိုင်ခွင့်ကို ကိုယ်တိုင် တာဝန်ယူပါ။

---

## English

**Recap → Myanmar** turns a recap/story video narrated in any language Whisper knows (English, Chinese,
Hindi, Korean, Japanese, Thai, …) into a Myanmar-narrated one on Windows. The **Splitter** tab cuts long
videos into parts.

### How it works
1. **Listen** — local Whisper (faster-whisper; NVIDIA GPU or CPU) writes the speech with word timestamps.
   **Source language** = Auto-detect lets the multilingual `base` model listen to the first 8 minutes
   first; English is heard by `small.en` (~460 MB), any other language by the multilingual `medium`
   (~1.5 GB; `"whisper_model_other": "small"` in config.json is faster on a PC without an NVIDIA GPU).
   Hindi and Urdu sound alike, so an Auto-detected "Urdu" is written as Hindi (choose Urdu to keep Urdu
   letters). Where Whisper writes few sentence marks, the end of a Whisper segment counts as a sentence end.
2. **Split** — sentence/clause/pause boundaries give short sync units (about 4.2 s, at most 5.6 s);
   more units = more sync anchors.
3. **Story memory** — Gemini reads the whole transcript first and keeps names, relationships and
   places consistent.
4. **Translate** — Gemini translates 40 units per request into natural spoken Burmese narration
   (no summary, no shortening, every unit keeps its own content), then an audit pass repairs
   omissions/shifts/duplicates. Letters of another script inside the Burmese (e.g. Georgian "მის"
   inside "ဧည့်ခန်း") are asked again, and if still there removed and logged.
5. **Voice** — Microsoft Edge TTS Myanmar voices (Thiha / Nilar). "Short pauses" trims the silence
   Edge puts around each clip (~0.25 s between lines instead of ~1 s).
6. **Smart Sync** — every unit owns a window of the original picture (the silence between two units
   is split at its middle, so the whole video is used). Each window is slowed down or sped up to the
   length of its Myanmar voice; it never plays faster than 1.25× (`max_video_speed`), and when the
   voice is shorter still the end of that window is cut. Frame counts are cumulative at 30 fps, so
   even hundreds of parts stay within half a frame of the voice (`SYNC OK … diff=…` in the log).
   Output ratio **16:9** (1920×1080), **9:16** (1080×1920), **1:1** (1080×1080) or **Original**
   (the source shape, long side at most 1920); when the source has another shape, **Fill** decides:
   Blur background, Black bars or Crop to fill. Optional zoom/flip; NVENC or libx264.
7. **Production tools** — blur boxes, title, logo and an extra text box placed on the preview.

The output omits the movie's original audio. The supplied opening's own soundtrack is retained under the GMR welcome; AI-selected background music applies only to the story narration.

### Requirements
Windows 10/11 64-bit · Python 3.12 64-bit (with tcl/tk, on PATH) · FFmpeg (`ffmpeg.exe` +
`ffprobe.exe` on PATH, in `C:\ffmpeg\bin`, or in a folder named `ffmpeg` here) · a free Gemini API
key ([aistudio.google.com/apikey](https://aistudio.google.com/apikey)) · internet. An NVIDIA GPU is
optional (without the CUDA 12 libraries Whisper falls back to the CPU by itself).

### Install
1. Download the repo (Code → Download ZIP) and unzip it.
2. Run **`INSTALL_REQUIREMENTS.bat`** (pip packages, Chromium for the Myanmar title renderer, and
   FFmpeg: when it is not on PATH or in `C:\ffmpeg\bin`, about 100 MB is downloaded into `ffmpeg\`).
   `[WinError 2] The system cannot find the file specified` means FFmpeg is missing — run it again.
3. Copy **`.env.example`** to **`.env`** and set `GEMINI_API_KEY=`. More keys
   (`GEMINI_IMAGE_PROJECT_1_KEY`, `GEMINI_IMAGE_PROJECT_2_KEY`, …) are used in turn when one is used
   up; after all keys the next model is tried
   (`gemini-3.5-flash → 3.5-flash-lite → 3.6-flash → 3.7-flash → 3.1-flash-lite`).
   If Gemini needs a proxy, add `GEMINI_PROXY=http://host:port` (a running v2rayN on
   `127.0.0.1:10808` is used automatically; `GEMINI_PROXY=none` forces direct).

Never share or commit your `.env` (it is in `.gitignore`).

The first run downloads the Whisper model (~460 MB for English, ~1.5 GB for other languages) from
huggingface.co; the log shows
`⬇️ Whisper model: … MB downloaded`. No account or HF_TOKEN is needed — the "unauthenticated
requests" line is only a warning. If huggingface.co does not open, use a VPN or set
`HF_ENDPOINT=https://hf-mirror.com` in `.env`.

### Use
Double-click **`RUN.bat`**:
- **Source Video** → Browse (or **Folder** for a batch; finished videos are skipped).
- **Save final to** — when a folder is chosen, each finished video is also saved there as
  `<video name>_Myanmar.mp4`.
- **Source language** (Auto-detect, English, Chinese, Hindi, …), **Edge TTS Voice / Speed** on the left.
- **Preview** in the middle: seek, Refresh Frame, drag the title/logo/text, draw blur boxes and animated logo GIF boxes.
- **Production Tools** on the right: Zoom, Flip, Voice vol, Short pauses, Ratio + Fill, blur and **+Logo Gift Box**,
  title, logo, extra text.
- **Prepare** — separate tab for human review of Burmese title/description, generic hashtags, timestamp chapters,
  and thumbnail. Pick one of five ranked original-film frames, shown at 130% digital zoom, for the consistent GMR graphic or upload your own.
  Both the untouched full-resolution frame and zoomed PNG are saved; open the candidate folder or export the selected PNG for PC editing.
  The official film name is prohibited in public title/description/tags/hashtags/chapter text. Save keeps the draft
  private; Publisher MCP preview does not upload. Upload requires completed review gates and a separate confirmation.
- **START / RESUME** — starts or continues; **STOP SAFELY** — stops at a safe point and keeps
  everything; **Open Job Folder**; **Edit Text** — read each English line next to its Burmese narration,
  fix the Burmese and Save; START / RESUME then re-voices only the edited lines. When a line gets no
  audio (e.g. English and Burmese mixed), the error names the line and offers to open Edit Text on it.
- Lines are whole English sentences (like the VoxCPM recap tool), so a sentence is never cut in two and told
  twice; a long sentence ends at a comma or a breath (24 s at most). A job translated with an older version
  keeps its 4-6 s lines when resumed.
- When Whisper listens for the wrong language it writes a few phrases again and again ("I'm not going to do
  it." ×40); when a quarter of the Whisper lines repeat, the job stops before translating (no Gemini quota
  used) — choose the right Source language (or Auto-detect) and start again.
- Gemini `User location is not supported for the API use`: Gemini refuses the country of your internet /
  VPN server — change the VPN server and START / RESUME.

### Prepare tab
After a render is complete, open **Prepare** and select the job. It loads the AI metadata draft for human editing.
The title is a few-word Burmese hook and the required ` (Retold by GMR)` suffix is added automatically. The official
movie name must stay out of the public title, description, tags, hashtags, chapter names, and thumbnail hook.
Chapter timestamps are derived from final narration timing; long recaps target 6–8 chapters (shorter videos may have fewer),
and the chapter list uses a high-contrast dark style. Chapter-title text is editable. Scan the original video for five
quality-ranked candidate frames; previews and generated thumbnails use a 130% centered digital zoom. The untouched
full-resolution source PNG and its 130%-zoom PNG are saved under the job's `prepare\thumbnail_candidates` folder;
use **Open frames folder** or **Export selected photo…** to customize them on the PC. After selecting a frame,
**Prepare & Preview** or **Upload** automatically renders its GMR 1280×720 thumbnail if one is not already selected;
you can also render it manually or upload your own image. The automated ranking checks frame quality only; it does not decide which moment
best represents the story. **START / RESUME** refreshes older cached chapter plans to the new density target while
reusing eligible narration. **Save Prepare Draft** writes the edited metadata and a private-by-default publisher
manifest without uploading. **Prepare & Preview** validates locally and does not call YouTube. **Upload** first runs
that preview, then shows the reviewed title, description, tags, thumbnail, privacy, and review choices for explicit
confirmation; upload progress is shown while it runs. **Publisher Setup…** checks the exact app Python, optional
dependencies, and OAuth client-file location locally. **Publisher tools…** provides follow-up status checks, thumbnail
retry, optional caption upload, playlist insertion, and Studio-verified recovery for interrupted uploads. Caption,
playlist, and status actions may request broader YouTube authorization; mutating follow-up actions have their own
confirmation, and none are silently included in the video upload. Install the optional publisher dependencies and
configure Google OAuth as described in `youtube_publisher\README.md`.

### Splitter tab
- **+ Videos / + Folder**, **Save to** (empty = `<video folder>\<name>_parts\`; files `<name>_part_01.mp4` …).
- **Each part** N minutes. **Smart cut** on: when the time is up in the middle of speech, it waits up to
  20 s (adjustable) and cuts in the pause most likely to end a sentence (also under background music); off:
  exact cuts. A last piece shorter than a quarter part (and 20 s) joins the part before it.
  **Check cuts** lists where the selected video will be cut.
- **Ratio** Original / 16:9 / 9:16 / 1:1 with **Fill** Blur background / Black bars / Crop to fill.
- **Text Box** and **Part Number** (`{n}` 1 2 3, `{mm}` ၁ ၂ ၃, `{total}` — in Myanmar digits too when `{mm}` is
  used), size / opacity / dark box, dragged on the preview.
- **START SPLIT / STOP**: a stopped split goes on from the first unfinished part; changed settings remake
  the parts. Every part is re-encoded so cuts are exact (NVENC when available).
- Edge TTS `403 Invalid response status`: Microsoft refuses many VPN / proxy servers — turn the VPN off (or
  change server), set the Windows clock automatically, or run INSTALL_REQUIREMENTS.bat again; on a network that
  needs a proxy put `EDGE_TTS_PROXY=http://127.0.0.1:<port>` in the .env.

Result: `jobs\<name>_<code>\edge_tts_smart_sync\final_edge_tts_smart_sync.mp4`
(plus `whisper_transcript.txt`, `timestamp_translations.json`, `smart_sync_plan.json`, `run.log`).

### Gemini TTS voice
**Narrator Voice** also lists `gemini:Charon`, `gemini:Kore`, … (5 male, 5 female) next to the Edge voices; they use the
keys of the same `.env`. Every line is its own request, so each one carries the same "one continuous narrator"
direction (same voice, age, pitch and pace for the whole video; dialogue read by that narrator). **Gemini voice
style** adds a delivery preference (e.g. calm storyteller) without changing the voice. A key whose daily quota is
used up is skipped; when all are, the run stops and finished lines are kept for START/RESUME. Needs a VPN in
Myanmar.

### Narration subtitles and video quality
**Narration Subtitle** (bottom of Production Tools): the spoken Burmese is burned in as subtitles — installed
Myanmar font, size, bold, text / outline colour, outline width, shadow, box colour and opacity, width; drag it on
the preview. Long lines become two-line cards timed on the voice; English glosses in ( ) are not shown. An SRT is
always written to `SRT_for_upload\` (not next to the video, where players would show it twice).

**Quality** (under Ratio): 1080p (as before) / 720p / 480p. Measured on 4 CPU threads without an NVIDIA card,
20 s of video: 1080p 52 s, 720p 9 s, 480p 3.6 s. Title, logo, text and subtitle sizes are scaled so the look is
the same; changing it re-renders only the video parts (translation and voice are kept). Splitter has it too.

### Advanced (`config.json`, created on the first START)
`ffmpeg_path`, `ffprobe_path`, `python_path`, `max_video_speed` (1.25),
`translation_batch_max_items` (40), `atomic_target_duration` / `atomic_max_duration` (4.2 / 5.6),
`translation_audit` (true), `title_font_path`, `overlay_blur_strength` (18),
`whisper_model_other` ("medium"; the Whisper model for languages other than English).

### Tests
`py -3.12 -m unittest discover -s tests` (offline; Gemini is mocked).

### Notes
Edge TTS is a Microsoft online service and Gemini is a Google API — follow their terms. You are
responsible for the rights to the videos you process.
