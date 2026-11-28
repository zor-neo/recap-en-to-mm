# Development Journal

This journal records milestones and decisions for the Recap → Myanmar project. Dates reflect the project history and current work; a feature being present in the repository is not the same as a production acceptance test.

## 2026-10-24 — Revamp branch begins

The current development line begins as a feature revamp of the existing Recap application. The project remains a Windows desktop workflow and keeps the GUI, job folders, external model adapters, and video renderer local.

## 2026-10-25 — Ingest, provider paths, and resumable work

The branch history records the Ingest/TMDB/character-card work and checkpoints around OpenRouter TTS and the narration/BGM pipeline. These checkpoints preserve a line between core Recap processing and optional integrations. A key reliability direction emerged: completed transcript, translation, and audio work should remain on disk so a stopped job can resume instead of starting over after a provider switch or post-processing error.

## 2026-10-26 — State checkpoint

A repository checkpoint captures the evolving application before the next feature layers. Job outputs and local configuration remain separate from tracked source; `jobs/`, `logs/`, `downloads/`, `.env`, and `config.json` are excluded by Git.

## 2026-10-28 — Production editing tools

The production surface expanded with frame ratio/fill controls, overlays, logos, animated watermark tools, and preview-driven placement. The objective is to keep these rendering controls optional and avoid changing ordinary narration planning unless a user enables them.

## 2026-11-07 — GMR opening and YouTube chapters

The opening/metadata milestone adds a packaged GMR opening, opening-audio handling, story-aware early-line decisions, Burmese metadata, and chapter titles tied to final narration time. Later user decisions refine the opening: do not synthesize a duplicate packaged greeting; remove source channel promotions while preserving a concise movie introduction when present; do not shift the later story footage out of sync.

## 2026-11-17 — Preserve edited source intros on fallback

A metadata fallback bug fix ensures user-edited source-intro decisions are not silently discarded when metadata generation falls back. This reinforces a core product rule: an AI fallback may reduce metadata quality, but it should not erase deliberate human edits.

## 2026-11-26 — Prepare and YouTube publishing workflow

A separate Prepare review step and optional YouTube publishing layer were added. The human review surface can inspect/edit upload copy, chapters, thumbnail, language, caption path, privacy, and policy disclosures. The publisher uses a validated manifest and local upload ledger; uploads and follow-up actions remain explicitly gated rather than being hidden inside rendering.

## 2026-11-28 — Caption reliability, startup isolation, timing, and public docs

The current pre-publication work focuses on correctness at integration boundaries:

- Use the final rendered video's canonical `SRT_for_upload/<video-stem>.srt` for caption upload, with Burmese language metadata, rather than selecting a stale or intermediate subtitle.
- Keep the Prepare tab from importing the publisher package merely to start the Recap UI; optional publishing should not prevent ordinary application startup.
- Bootstrap the project root in the render worker so sibling packages such as `services/` resolve when launched as a child process.
- Preserve the previously approved opening timeline: a 4.0-second opener plus a 0.7-second natural pause places the first retained narration at 4.7 seconds. The CC reminder remains an overlay on continuing footage, not a timeline segment.
- Replace the oversized root README with a short entry point, retain the detailed guide separately, and add source-grounded architecture and journal documents.

## Product decisions worth keeping visible

- **Human review before publication:** generated title, description, chapters, thumbnail, audience and disclosure choices are editable, not final truth.
- **No false algorithm promises:** better metadata can improve clarity and search relevance, but it cannot guarantee views, recommendations, YPP approval, or earnings.
- **Movie rights remain independent:** metadata and TTS do not make source footage copyright-safe or prove reused-content eligibility.
- **BGM requires listening and rights review:** prompt-derived tags are provisional; loop seams, speech masking, and commercial-use terms must be checked.
- **Keep progress reusable:** TTS provider switches, changed lines, and post-processing failures should preserve completed units whenever fingerprints still match.

## Open validation checklist

- Install the documented dependencies in the supported Python 3.12 environment and run the full suite there. The available Python 3.13 environment used during this publication-preparation session lacked some app dependencies, so its full-suite result was not a clean acceptance signal.
- Run a complete long-form job and verify source-agnostic intro removal, 4.7-second example timing, picture/audio duration, Burmese SRT and spoken-language metadata, and final YouTube chapter timestamps.
- Exercise Gemini quota exhaustion, OpenRouter/Edge fallback, stop/resume, and a failure after TTS but before final mux.
- Audition BGM transitions and loop seams on headphones and a phone speaker; confirm rights and commercial-use status before relying on the music for monetized releases.
- Verify actual YouTube processing, HD rendition availability, caption display/timing, thumbnail, and the correct authorized channel in Studio.
