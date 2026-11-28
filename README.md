# Recap → Myanmar

A Windows desktop app for turning a recap video into a Burmese-narrated version while keeping narration and picture in sync. It also prepares chapters, captions, metadata, and a thumbnail for a person to review before any optional YouTube upload.

## What the app does

1. Transcribes the source video with Whisper and keeps timestamped text for editing.
2. Uses story context to plan and translate narration into Burmese, with safeguards for names and movie titles.
3. Generates speech with Google Gemini, OpenRouter as an alternative, or Microsoft Edge TTS.
4. Reuses saved work when possible, matches the video to the narration, and applies restrained audio processing, optional story-aware music, subtitles, and overlays.
5. Opens a separate **Prepare** tab for human review of the title, description, chapters, captions, and thumbnail. YouTube publishing is optional and has explicit review/confirmation gates.

## Development status

The repository contains the end-to-end desktop workflow and its optional YouTube publishing layer. Treat it as an actively developed project: test on a normal job before relying on a change. Background-music rights, loop quality, and some real-provider/render acceptance checks still require human review; AI generation alone is not proof of commercial-use clearance.

## Quick start (Windows)

1. Install **64-bit Python 3.12** with Tkinter.
2. Run `INSTALL_REQUIREMENTS.bat`.
3. Copy `.env.example` to `.env` and add the Google `GEMINI_API_KEY`. An OpenRouter key can be added as `OPENROUTER_API_KEY` for the alternative TTS route. Keep `.env` private.
4. Run `RUN.bat` and choose a source video.

FFmpeg and ffprobe are required; the installer can set them up. Full Google OAuth and publisher setup is documented in [`youtube_publisher/README.md`](youtube_publisher/README.md).

## Development notes

- Tests: `py -3.12 -m unittest discover -s tests -v`
- Per-job transcripts, checkpoints, renders, and logs are local output, not source files.
- Do not commit `.env`, `config.json`, OAuth client files, tokens, or publisher state. The repository ignores these.

## Project documents

- [Expanded user guide](docs/USER_GUIDE.md)
- [Architecture overview](docs/ARCHITECTURE.md)
- [Development journal](docs/DEVELOPMENT_JOURNAL.md)
- [Audio and BGM follow-up plan](DEV_FUTURE_PLAN.md)
- [BGM prompt bank](BGM_PROMPTS.md)

No license file is included. Public visibility by itself does not grant reuse permission for the source or its media assets.
