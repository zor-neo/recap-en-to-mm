# Recap BGM Prompt Bank

These prompts are candidate library assets for the Recap engine, not generated tracks. They target Google's current Gemini API full-track model, `lyria-3.5`; the separate clip-preview model is fixed at 30 seconds. Lyria 3.5 can create full tracks of a couple of minutes, with duration influenced by the prompt. The prompts below request 2:30 (150 seconds) so each stays comfortably within the model's full-track range. [1]

Google's guidance recommends specifying genre/style, mood, instruments, tempo, and musical progression. Each prompt explicitly requests instrumental music because these tracks must sit under spoken Burmese narration. [2] [3]

## Shared library direction

Use the prompts as individual single-generation calls. Keep the core mix restrained and stable: vary energy through instrumentation and density rather than a large master-volume swell. Request no vocals, lyrics, humming, spoken words, famous-artist imitation, recognizable melodies, stingers, or abrupt ending hits. Leave room for the narrator, especially in the speech-presence range. Ask for the ending to return to the opening's harmonic and textural state for a loop-friendly seam, but listen-check the actual result; prompt wording cannot guarantee a mathematically seamless loop.

Start with six tracks from the families that best match the channel's scripts. The other two prompts are alternates. Generate a few candidates per prompt only if the first version fails the intended mood or loop test; Lyria results can vary between calls. Save the exact prompt used for every accepted take.

## Candidate prompts

### 1. Neutral investigative / exposition bed

Tags: `cinematic`, `documentary`, `investigative`, `neutral`, `low-to-medium`; suggested intensity range 1–4/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly cinematic documentary underscore at 82 BPM in a restrained D-Dorian color. It must sit beneath continuous Burmese narration: muted felt-piano ostinato, warm low strings, a soft analog pad, and a very light brushed pulse. Keep the arrangement spacious and the midrange uncluttered; no lead melody competing with speech, no sharp attacks, no cymbal crashes, no dramatic stingers, and no sudden loudness jumps. Keep perceived level steady and build only by adding or removing quiet layers. [00:00–00:20] Begin with a soft pad and two-note piano motif, intensity 1/10. [00:20–00:55] Add a subtle low pulse, intensity 2/10. [00:55–01:20] Add gentle cello movement without raising the master level, intensity 3/10. [01:20–01:45] Reach a calm, focused peak with slightly fuller strings, intensity 4/10. [01:45–02:15] Remove layers gradually, intensity 2/10. [02:15–02:30] Return to the opening piano, pad, and harmonic state, intensity 1/10, with no final hit so the track can be crossfaded into a loop.
```

### 2. Mystery / investigation / quiet suspense

Tags: `mystery`, `investigation`, `curious`, `uneasy`, `low-to-medium`; suggested intensity range 2–5/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly psychological mystery underscore at 76 BPM in D minor. Use a restrained low piano pattern, soft bowed cello, a rounded sub pulse, and a faint granular texture. Make it curious and quietly uneasy rather than frightening. Keep the rhythm steady, the mix sparse under Burmese narration, and the speech-presence range uncluttered. No clock ticks, no heartbeat effects, no horror stingers, no risers, no impacts, and no sudden volume swells. [00:00–00:20] Establish a soft low-piano motif and distant pad, intensity 2/10. [00:20–00:55] Add a quiet pulse and sparse cello notes, intensity 3/10. [00:55–01:20] Introduce a second, slightly tense harmony, intensity 4/10. [01:20–01:45] Reach a controlled suspense peak through texture, not louder drums, intensity 5/10. [01:45–02:15] Thin back to the original pulse, intensity 3/10. [02:15–02:30] Return to the opening motif and tonal state, intensity 2/10, avoiding a closing cadence so a loop crossfade is natural.
```

### 3. Psychological dread / dark thriller

Tags: `dark`, `psychological`, `dread`, `thriller`, `low`; suggested intensity range 1–4/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly dark psychological-thriller bed at 68 BPM in C-sharp minor. Use a low, soft bowed-string drone, a muted piano note pattern, quiet reversed-like airy textures, and a very restrained low pulse. It should suggest uncertainty and danger without horror clichés. Keep the perceived level even and the texture low-density beneath Burmese narration. No screams, metallic shrieks, booms, impacts, jump-scare stingers, dissonant blasts, or sudden loud changes. [00:00–00:20] Start with an almost still low drone and one distant piano tone, intensity 1/10. [00:20–00:55] Add a slow muted pulse, intensity 2/10. [00:55–01:20] Introduce a faint upper-string tension tone, intensity 3/10. [01:20–01:45] Deepen the atmosphere slightly without a volume jump, intensity 4/10. [01:45–02:15] Remove the upper tension and return toward the sparse drone, intensity 2/10. [02:15–02:30] Match the opening drone and tonal color, intensity 1/10, with no ending accent so the bed can loop.
```

### 4. Action / pursuit / immediate danger

Tags: `action`, `pursuit`, `peril`, `cinematic`, `medium-to-high`; suggested intensity range 4–7/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly action-thriller underscore at 110 BPM in E minor, with a controlled 4/4 pulse. Use tight muted low toms, pulsing low strings, restrained synth bass, and short rhythmic ostinatos. It should feel urgent and propulsive, but remain background music under Burmese narration: avoid busy lead lines and keep the speech-presence range clear. No huge trailer drums, cymbal crashes, brass stabs, impacts, risers, or explosive drops. Keep perceived loudness steady; increase intensity through rhythm and layer density rather than a master-volume swell. [00:00–00:20] Begin with a restrained pulse and low ostinato, intensity 4/10. [00:20–00:55] Add muted tom accents and a second rhythmic layer, intensity 5/10. [00:55–01:20] Increase motion with tighter strings, intensity 6/10. [01:20–01:45] Reach a focused peak at intensity 7/10 without overpowering speech. [01:45–02:15] Remove the extra layer and return to intensity 5/10. [02:15–02:30] Match the opening pulse and bass pattern, intensity 4/10, no final hit, loop-friendly ending.
```

### 5. Emotional drama / loss / revelation

Tags: `drama`, `reflective`, `loss`, `revelation`, `low-to-medium`; suggested intensity range 1–5/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly emotional drama underscore at 72 BPM in A minor. Use intimate felt piano, warm cello, a thin sustained string pad, and occasional soft guitar harmonics. The feeling is sincere, reflective, and humane, not sentimental or melodramatic. Leave generous space for Burmese narration; no lead melody that competes with speech, no percussion hits, no huge orchestral swell, and no sudden loudness change. [00:00–00:20] Start with a quiet piano figure, intensity 1/10. [00:20–00:55] Let a soft cello note enter beneath the piano, intensity 2/10. [00:55–01:20] Add restrained strings and a little harmonic warmth, intensity 3/10. [01:20–01:45] Reach a moving but controlled emotional lift, intensity 5/10 through added layers rather than volume. [01:45–02:15] Resolve gently and remove the cello, intensity 2/10. [02:15–02:30] Return to the opening piano voicing and sparse texture, intensity 1/10, without a final cadence so the music can loop.
```

### 6. Hope / romance / resilience

Tags: `hopeful`, `romantic`, `resilience`, `warm`, `low-to-medium`; suggested intensity range 2–5/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly hopeful cinematic underscore at 88 BPM in G major. Use warm acoustic guitar, soft felt piano, gentle legato strings, and very light brushed percussion. Make it tender and quietly optimistic, suitable for a reunion, recovery, or romantic resolution. Keep it understated beneath Burmese narration with a clear speech-presence range; no pop-song hook, no vocal-like synth, no heavy drums, no sugary bell sounds, and no sudden volume lift. [00:00–00:20] Begin with soft guitar and piano, intensity 2/10. [00:20–00:55] Add a light brushed pulse and warm sustained strings, intensity 3/10. [00:55–01:20] Introduce a gentle upward-moving harmony, intensity 4/10. [01:20–01:45] Reach a modest hopeful lift, intensity 5/10 without a large dynamic swell. [01:45–02:15] Return to the simpler guitar-piano arrangement, intensity 3/10. [02:15–02:30] Match the opening harmony and instrumentation, intensity 2/10, no final accent, loop-friendly.
```

### 7. Wonder / adventure / science-fiction or fantasy

Tags: `wonder`, `adventure`, `science-fiction`, `fantasy`, `medium`; suggested intensity range 2–6/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly wonder-and-adventure underscore at 92 BPM in B Dorian. Use airy analog synth pads, a soft plucked-string arpeggio, low warm strings, subtle frame-drum-like percussion, and a few glassy tones kept quiet. Make it curious and expansive rather than a loud trailer cue. Keep the arrangement spacious and speech-friendly under Burmese narration; no vocal choir, no sharp high-frequency lead, no massive impacts, and no sudden volume jumps. [00:00–00:20] Open with a soft pad and a simple plucked motif, intensity 2/10. [00:20–00:55] Add a gentle pulse and low-string support, intensity 3/10. [00:55–01:20] Introduce a subtle new harmonic color, intensity 4/10. [01:20–01:45] Reach a broad, luminous peak by adding layers, intensity 6/10, not by raising the master level. [01:45–02:15] Remove the extra layers and return to curiosity, intensity 3/10. [02:15–02:30] Restore the opening pad and motif at intensity 2/10, leaving a loop-compatible ending with no final hit.
```

### 8. Light wit / quirky character moments

Tags: `light`, `witty`, `quirky`, `playful`, `low-to-medium`; suggested intensity range 1–4/10.

```text
Instrumental only, no vocals, lyrics, humming, or spoken words. Create an original 2:30 (150-second) loop-friendly light cinematic-comedy bed at 100 BPM in G major. Use muted pizzicato strings, soft marimba, rounded upright bass, and delicate brushed taps. The mood is observant, gently mischievous, and charming, never childish or slapstick. Keep the music sparse under Burmese narration; no cartoon boings, whistles, claps, loud percussion, fast lead runs, or abrupt stingers. Maintain steady perceived loudness and let the playful feeling come from rhythm and note choice. [00:00–00:20] Start with a small pizzicato motif, intensity 1/10. [00:20–00:55] Add a soft bass pulse and a few marimba notes, intensity 2/10. [00:55–01:20] Add gentle rhythmic movement, intensity 3/10. [01:20–01:45] Reach a playful but restrained peak, intensity 4/10. [01:45–02:15] Reduce to the original motif, intensity 2/10. [02:15–02:30] Return to the same opening motif and harmonic state, intensity 1/10, without an ending accent so the track can loop.
```

## Draft asset-registration record

Create a registry entry for every generated candidate, not just the approved tracks. Keep its exact prompt text because same-prompt generations can differ. The Gemini API documents the `lyria-3.5` full-track model, 44.1 kHz stereo output, optional WAV response, and SynthID watermarking. Record the model and output facts returned by the actual generation surface rather than assuming every UI exposes an API request ID. [1] [4]

```json
{
  "asset_id": "bgm_mystery_001",
  "status": "candidate",
  "file": "bgm_mystery_001.wav",
  "sha256": null,
  "generation": {
    "provider": "Google",
    "surface": "Gemini API",
    "model_id": "lyria-3.5",
    "prompt_id": "mystery_investigation",
    "prompt_version": 1,
    "prompt_text": "<store the exact prompt used>",
    "prompt_sha256": null,
    "generated_at_utc": null,
    "request_id": null,
    "synthid_expected": true
  },
  "music": {
    "genre_tags": ["cinematic", "mystery"],
    "mood_tags": ["curious", "uneasy"],
    "intensity_min_10": 2,
    "intensity_max_10": 5,
    "tempo_bpm": 76,
    "key": "D minor",
    "instrument_tags": ["felt piano", "cello", "soft pulse"],
    "vocals": false,
    "narration_safe": true,
    "loop_start_ms": null,
    "loop_end_ms": null,
    "crossfade_ms": null,
    "loop_test": "untested"
  },
  "audio": {
    "duration_ms": null,
    "sample_rate_hz": null,
    "channels": null,
    "integrated_lufs": null,
    "loudness_range_lu": null,
    "true_peak_dbtp": null
  },
  "rights_review": {
    "status": "pending",
    "terms_checked_at": null,
    "commercial_use_verified": false,
    "attribution_required": null,
    "attribution_text": null,
    "content_id_status": "unknown",
    "territory_or_expiry_limits": null,
    "evidence_path": null
  },
  "editorial_review": {
    "approved": false,
    "speech_masking_score_5": null,
    "loop_seam_score_5": null,
    "review_notes": null
  }
}
```

The `rights_review` fields are deliberately unverified until current terms and any required permissions are checked. Lyria documents safety checks and SynthID watermarking; do not request artist imitation or copyrighted lyrics, and do not attempt to remove the watermark. [1] [4] [5]

## References

[1]: https://ai.google.dev/gemini-api/docs/music-generation "Gemini API music generation documentation"
[2]: https://cloud.google.com/blog/products/ai-machine-learning/ultimate-prompting-guide-for-lyria-3-pro "Google Cloud Lyria prompting guide"
[3]: https://deepmind.google/models/lyria/prompt-guide/ "Google DeepMind Lyria prompt guide"
[4]: https://deepmind.google/models/lyria/ "Google DeepMind Lyria model overview"
[5]: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/music/overview "Google Cloud Lyria overview"
