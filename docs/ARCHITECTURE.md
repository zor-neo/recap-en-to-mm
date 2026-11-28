# Architecture Overview

## 1. Scope and design

Recap is a local Windows desktop application built around Python, Tkinter, FFmpeg/ffprobe, Whisper, external language/TTS services, and per-job files. It is not a hosted service: the source video, working files, checkpoints, and finished render stay on the user's computer. The optional YouTube publisher is a separate package and process boundary; it is not part of the render engine.

The main design choices are:

- Keep the GUI responsive by running long work in child processes and relaying structured events to the controller.
- Preserve costly work in job folders so stop/resume and narrowly targeted edits do not require redoing every stage.
- Treat the narration timeline as an explicit plan, not an assumed match to source-video duration.
- Separate human metadata review from rendering and from irreversible YouTube actions.
- Keep API/OAuth credentials and generated job data out of version control.

## 2. Runtime components

| Component | Responsibility |
|---|---|
| `RUN.bat` | Starts the Windows application using the configured Python environment. |
| `app/controller.py` | Tkinter application shell: source and job selection, settings, job lifecycle, subprocess supervision, logs/progress, and the Prepare tab. It creates local configuration and job/output folders. |
| `app/planner_worker.py` | Small child-process entry point for planning. It reads a JSON configuration, instantiates `RecapPlanBuilder`, and reports log/progress/result events to the controller. |
| `app/recap_planner.py` | Planning pipeline: Whisper transcription, timestamped units, story-context memory, early-intro classification, Burmese translation and validation, chapter/metadata planning, and resumable plan outputs. |
| `app/bgm_planner.py` | Evaluates broad story windows, matches mood/intensity to registered BGM metadata, and caches music cues. The model evaluates narrative context; program logic chooses from the local catalog. |
| `app/render_worker.py` | Isolated render/TTS child process. It bootstraps project-root imports, handles progress and fallback requests, and runs the renderer. |
| `app/core.py` | `EdgeSmartSync` render engine: loads the plan, reuses or generates narration segments, creates timing maps, normalizes/mixes audio, renders synchronized video segments, applies overlays, and writes final sidecars. |
| `app/gemini_tts.py`, `app/openrouter_tts.py` | Provider-specific speech generation adapters. `app/core.py` also coordinates the Edge TTS route and resumable fallback selection. |
| `app/audio_postprocess.py` | Joined-narration EQ, continuous onset control, loudness measurement/normalization, and story-music mixing/ducking. Original per-segment TTS WAVs remain available for reuse. |
| `app/opening_intro.py` | Opening-video/audio preparation, timeline helpers, CC-reminder timing, chapter-title rendering support, and opening audio/video splice utilities. |
| `app/youtube_metadata.py`, `app/thumbnail_tools.py` | Metadata normalization/validation, chapter timestamp helpers, public-copy checks, thumbnail frame selection, and branded thumbnail generation. |
| `app/prepare_tab.py` | Human review/edit surface for metadata, chapters, thumbnail, captions, privacy and policy choices. Kept separate from the ordinary render path. |
| `youtube_publisher/` | Optional MCP/CLI publishing layer: manifest validation, local OAuth, YouTube Data API operations, upload ledger, caption reconciliation, and explicit action gates. Optional dependencies are installed separately. |
| `tests/` | Offline unit and regression tests. External providers are generally mocked; tests do not replace listening or live-channel validation. |

## 3. End-to-end data flow

```text
RUN.bat
  └─ app/controller.py (Tkinter UI and job supervisor)
       ├─ planner_worker.py (separate child process)
       │    └─ RecapPlanBuilder
       │         ├─ Whisper transcript + source timestamps
       │         ├─ resumable story-context memory
       │         ├─ source-agnostic greeting/promo/movie-intro decision
       │         ├─ BGM cue reasoning and deterministic local-catalog selection
       │         ├─ Burmese translation + title/name/genre validation
       │         └─ smart-sync plan, chapter draft, and metadata sidecars
       ├─ user text actions (edit/apply Whisper-stage or translation-stage JSON)
       └─ render_worker.py (separate child process)
            └─ EdgeSmartSync
                 ├─ resumable TTS segment generation/provider fallback
                 ├─ narration join → restrained processing → loudness master
                 ├─ optional BGM mix and subtitle/SRT generation
                 ├─ frame-locked video segments + opening/production overlays
                 └─ final MP4, timing plan, checkpoints, logs, metadata files
                      └─ Prepare tab: human review/edit
                           └─ local publisher MCP/CLI: preview → gated upload → reconcile captions/status
```

The workers communicate using newline-delimited JSON event records prefixed with `@@VRS_EVENT@@`. The controller handles UI updates and user choices; a worker can be stopped safely and restarted from persisted job state.

## 4. Planning and edit boundaries

The planner retains source text and timing separately from the Burmese narration. It builds story context before translating so names, relationships, places, and terminology remain consistent across batches. Early source lines are classified for channel-specific greetings/promos and a concise film introduction; the opening decision is source-agnostic, and a direct-to-story source should not lose its first plot line.

The project supports two file-based edit/apply stages plus direct in-app line editing:

1. Whisper-stage source/transcript edits, then an explicit apply action.
2. Post-translation Burmese edits, then an explicit apply action.
3. Hand-edits in the narration editor.

An apply action updates the relevant plan/checkpoint so the next render can reuse unchanged segments. A change to one unit is intended to invalidate only dependent work, not force fresh transcription or regeneration of every unchanged audio line.

Typical job artifacts include `whisper_transcript.txt`, `timestamp_translations.json`, `smart_sync_plan.json`, `bgm_cue_plan.json`, `youtube_metadata.json`, upload-manifest JSON, logs, cached TTS/video parts, checkpoints, and the final media. The exact job contents vary by source and enabled options. Job folders are ignored by Git.

## 5. Rendering, audio, and timeline behavior

For each retained narration segment, the plan associates source-video start/end with rendered-audio start/end. Video timing is frame-locked against the synthesized audio; chapters and subtitles use the resulting audio timing. The narration remains the timing anchor for Smart Sync.

When the GMR opening is enabled, the four-second picture and supplied opening audio are handled separately. The audio is prepared as 24 kHz stereo PCM for compatibility but the supplied gain/fade is not intentionally reworked. A measured natural pause after a removed source intro is retained; a 0.7-second pause means the first retained narration starts at 4.7 seconds. The CC reminder is a video-only overlay at approximately 5 seconds and does not add a dedicated pause. Story BGM is held until the configured safety floor and opening-audio tail have passed.

Narration processing is applied to the joined track rather than independently normalizing every short file. This avoids making each sentence sound like a new compressor attack. The BGM evaluator may select no track; when music is selected, the mixer places it beneath speech with restrained ducking and transitions. Prompt-derived tags and generated audio still require human listening, rights, and loop-seam checks.

The renderer writes the final Burmese SRT alongside the render under `SRT_for_upload/` using the final video basename. The publisher resolves that canonical path rather than searching arbitrary job files.

## 6. Prepare and publishing boundary

Prepare is a review stage, not an implicit upload. It allows a person to edit the Burmese public title/description, chapters, tags/hashtags, thumbnail, privacy, audience, rights, and synthetic-media choices. The app generates a manifest from reviewed local data and exposes a local MCP/CLI publisher.

The publisher:

- validates manifest fields and file types/sizes;
- restricts media to configured allowed roots (by default the repository's `jobs/` folder);
- stores OAuth tokens and an idempotent upload ledger locally, outside tracked source;
- requires explicit confirmation and completed review fields;
- blocks public/scheduled uploads unless the corresponding opt-in environment setting is enabled;
- applies the spoken-audio language and attempts the timed caption track as separate resumable stages;
- reconciles caption retries to avoid duplicate tracks and prevents a blind repeat of an uncertain video upload.

A human must check the authorized channel, copyright/rights status, YPP policy fit, thumbnail/title/description accuracy, and any required YouTube disclosures. Metadata tools cannot guarantee recommendations, views, monetization, or YPP acceptance.

## 7. Configuration and local data

- `requirements.txt` describes the main app dependencies; `INSTALL_REQUIREMENTS.bat` is the supported Windows setup path.
- `.env.example` documents placeholder names for Gemini and optional OpenRouter/edge proxy settings. The real `.env` is ignored.
- `config.json` stores local app settings and is ignored.
- OAuth client JSON, tokens, and upload state live under ignored publisher folders or user-configured paths.
- `BGMs/bgm_library.json` stores catalog metadata; `BGM_PROMPTS.md` records prompts. User media, overlays, and opening assets are separate from transient `jobs/`, `downloads/`, and `logs/` outputs.

Never add API keys, OAuth client-secret JSON, refresh tokens, or per-job content to tracked documentation or commits.

## 8. Verification and known limits

Offline tests cover planning rules, timing, manifest validation, idempotent publisher gates, audio processing, and import/startup regressions. Live Gemini/OpenRouter/Edge behavior, a full YouTube upload, long-form render sync, and human listening checks require separate acceptance runs.

The audio/BGM follow-up plan records remaining work: a clean full test run in the supported Python 3.12 environment, fallback and interruption/resume trials, loop and speech-masking review, and rights/commercial-use confirmation for music assets. See [`DEV_FUTURE_PLAN.md`](../DEV_FUTURE_PLAN.md).
