# Recap Engine — Development Future Plan

**Status:** First implementation integrated in the Recap engine. Remaining work is dependency installation on the user's Python 3.12 environment, listening-based tuning, and BGM rights/loop/editorial review.

## Goal

Make narration levels consistent across short TTS segments and provider switches, then add restrained, story-aware background music (BGM) that supports the narration without competing with it. The output must remain resumable and preserve exact segment timing.

## Prerequisite: preserve TTS fallback progress — implemented

The core now saves the selected fallback provider and voice before the first fallback segment is generated, restores them after restart, and can reuse prior provider audio only when the saved narration/timing content fingerprint matches an intact WAV. Raw generated files remain untouched, so a post-TTS failure does not repeat successful TTS work. Offline regression tests cover cross-provider reuse and rejection of changed/missing audio.

## Stage 1 — narration level consistency

Run after every planned TTS segment has a valid WAV and the clips have been joined into one raw narration master, but before final mux. The specific symptom to solve is a louder opening attack inside each individual TTS clip, followed by quieter speech; played consecutively, this sounds like a burst at every sentence start. The current tuning measures 10-ms windows at each saved segment boundary and applies a smoothly released correction only when its opening exceeds the following voiced body by more than 3.5 dB, capped at 1.0 dB. This intentionally reduces both how often and how much the onset stage changes the voice; review it against Edge and fallback-provider samples after the next render.

Keep original TTS WAVs immutable. Preserve the concatenated raw narration in the work folder, write the processed narration-only master separately, and checkpoint the source fingerprint, boundary corrections, before/after loudness and true peak, applied programme gain, output path, and processing version. A failure here should resume post-processing from its checkpoint without calling TTS again.

Do not independently normalize each clip or restart a compressor/automatic-gain-control envelope at every file boundary; that can make each sentence sound like a fresh loud onset. Use `pyloudnorm` for integrated loudness measurement and final program gain, but use a separate, continuous short-term gain-riding step to reduce only the measured opening excess. Measure 10-ms frames around saved segment boundaries in the joined narration and keep the single gain curve continuous across those boundaries, so attack/release behavior does not reset for each sentence. Smooth and cap corrections after listening tests, while preserving consonant clarity and natural emphasis. The documented default `pyloudnorm` analysis block is 400 ms, so very short analysis windows should be combined with neighboring speech rather than treated as independent targets.

For a dialogue-only narration track, use **−18 LUFS integrated dialogue loudness** as the initial distribution target and keep maximum true peak at or below **−1 dBTP** before lossy encoding. AES TD1008 recommends −18 LUFS for measurable speech (with a +1 LU upper tolerance) and a −1 dBTP maximum for lossy streams. This is cross-platform streaming guidance, not a YouTube-mandated LUFS setting; YouTube's published upload settings specify encoding formats but no LUFS target. [AES TD1008](https://aes.org/wp-content/uploads/2024/01/20210924%5FTD1008%5Fv3.13.pdf) [YouTube upload encoding settings](https://support.google.com/youtube/answer/1722171?hl=en)

Preserve intended pauses and the video timeline. Do not add fixed fade-ins at every sentence start, since these may soften consonants without correcting the underlying level burst. Use tiny boundary fades only if a measured click requires them. The only EQ is the restrained, user-approved pass on the joined narration (70 Hz high-pass, −0.7 dB at 280 Hz, +0.5 dB at 3.6 kHz, +0.8 dB high shelf at 10 kHz); do not EQ individual TTS clips or add routine denoising or reverb. `pyloudnorm` performs loudness measurement/gain normalization, not continuous gain riding or true-peak limiting; verify true peak separately and use a transparent limiter only if the ceiling would otherwise be exceeded. [pyloudnorm](https://github.com/csteinmetz1/pyloudnorm)

## Stage 2 — BGM library and metadata

The first catalog now contains the eight user-generated, prompt-ordered tracks in `BGMs/` (about 146–150 seconds each). The [Lyria 3.5 prompt bank](BGM_PROMPTS.md) covers neutral exposition, mystery, dread, action, emotional drama, hope/romance, wonder/adventure, and light comedy. Their exact prompt text/hash, file SHA-256, measured audio properties, prompt-derived tags, and explicit pending rights/editorial fields are registered in `BGMs/bgm_library.json`. Google Gemini generation surface/model/request IDs remain unconfirmed in the registry and should be filled only when known. The measured source files are hot (about −12 LUFS with some true peaks above 0 dBTP); the runtime mixer attenuates them rather than treating their raw levels as a safe narration bed. Rights, speech-masking, and loop-seam status remain pending.

Register every candidate—including rejected takes—with both musical and rights metadata so the program can select it safely and the creator can verify monetization use:

- Stable ID, filename, duration, SHA-256, source, license/permission proof, commercial-use status, attribution text, Content ID status if known, and any territory or expiry restrictions.
- Generation provenance: provider/surface, exact model ID, prompt ID/version, full prompt text and hash, generation timestamp, request ID if exposed, output format, and SynthID/watermark status. Treat commercial rights as pending until the applicable current terms and any permissions have been reviewed; do not infer monetization clearance from generation alone.
- Mood and narrative-use tags, intensity/energy range, tension/relief character, instrumentation, presence of vocals, tempo/BPM, key where known, and arrangement/density notes.
- Integrated loudness, loudness range, true peak, sample rate, channels, and intended mix gain.
- Loop start/end points, clean seam or crossfade guidance, and optional intro/outro or cue markers.
- Editorial checks: loop seam passed/failed, speech-masking score, approval status, and reviewer notes.

Do not simply normalize every music track to the narration target. Store its loudness and mix it relative to the dialogue anchor so tracks of different production levels can be balanced consistently.

## Stage 3 — AI intensity evaluation and deterministic selection

After Whisper extraction and the existing whole-story context pass, but before translation, ask the evaluator to score narrative windows—not every individual TTS sentence. The evaluator returns music-allowed/silence, mood tags, intensity (0–10), confidence, and reason; it does not choose an asset ID. The first implementation records those scores plus source start/end, catalog fingerprint, and prompt version in a separately resumable `bgm_cue_plan.json`. Deterministic program logic maps the score to asset mood tags/intensity bands and maps source time onto the final narration timeline after TTS.

The first implementation processes broad ~90-second windows, applies a small continuity bonus to a fitting prior track, merges adjacent same-track windows into continuous spans, and caches each decision immediately. Changes create a fade and short silence gap; one track can continue as long as it fits. AI scores the emotional arc; deterministic code chooses only registered assets and enforces safe levels. Cue cache fingerprints include the story context and exact audio-file hashes, so a changed context or library triggers reevaluation without discarding Whisper or translation checkpoints.

## Stage 4 — restrained mix and quality checks

Mix the PyLoudnorm-mastered narration with the chosen BGM after the cue plan is fixed. The current target is BGM near −24 LUFS before speech ducking, caps its pre-mix true peak, applies sidechain compression under dialogue, limits the final mix to −1 dBFS, and adds 1.2-second track fades plus a 0.35-second gap at direct changes. Same-track spans are merged and repeated as needed. The generated files' loop seams have not yet been auditioned or crossfade-approved; listen-check on headphones and phone speakers and tune ducking/transitions before routine publishing. The narration remains the loudness anchor.

Offline tests now cover BGM catalog path safety and cached choices, same-track continuity, cross-provider audio reuse after a saved fallback, cue-time mapping, FFmpeg ducked music mixing, and normalization/mix checkpoint reuse. Full acceptance still needs a Python 3.12 install of updated requirements (this development interpreter lacks NumPy, already required by the project), an Edge-only run, Gemini-to-Edge/OpenRouter fallback, stop-and-resume after a fallback segment, normalizer interruption, loop-boundary audition, and playback checks on headphones and a phone speaker. Confirm that post-processing failure never discards raw audio or translation/context checkpoints.

## Standards and tool references

- [AES TD1008 PDF](https://aes.org/wp-content/uploads/2024/01/20210924%5FTD1008%5Fv3.13.pdf) — streaming distribution loudness recommendations, dialogue target, and true-peak guidance.
- [EBU R 128 Supplement 2: Loudness in Streaming](https://tech.ebu.ch/docs/r/r128s2.pdf) — gives streaming distribution context and ranges; it is not a YouTube-specific target.
- [ITU-R BS.1770](https://www.itu.int/rec/R-REC-BS.1770) — current in-force page for programme loudness and true-peak measurement algorithms.
- [pyloudnorm documentation](https://github.com/csteinmetz1/pyloudnorm) — Python integrated loudness measurement and normalization API.
- [YouTube recommended upload encoding settings](https://support.google.com/youtube/answer/1722171?hl=en) — official YouTube upload settings; no LUFS target is specified there.
- [Gemini API music generation](https://ai.google.dev/gemini-api/docs/music-generation) — Lyria 3.5 full-track model, prompt-controlled duration, instrumental directive, output formats, variability, and SynthID.
- [Google Cloud Lyria prompting guide](https://cloud.google.com/blog/products/ai-machine-learning/ultimate-prompting-guide-for-lyria-3-pro) — prompt dimensions and timed musical structure.
- [Google DeepMind Lyria prompt guide](https://deepmind.google/models/lyria/prompt-guide/) — genre, tempo, instrumentation, and dynamics guidance.
