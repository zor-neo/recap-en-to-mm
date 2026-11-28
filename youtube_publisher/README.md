# Recap YouTube Publisher (separate layer)

This package is an **optional publishing layer**, isolated from Recap's translation, context reasoning, TTS, Smart Sync, and rendering engine. The Recap app's separate **Prepare** tab can edit the metadata manifest and invoke this layer through a local MCP stdio client; the publisher does not run inside the render pipeline. The package also accepts an agent-authored JSON manifest directly. It provides an offline preview, an explicitly gated resumable upload, automatic upload of the job's timed Burmese SRT when configured, thumbnail/playlist tools, and processing-status checks.

## Install the optional dependencies

From the repository root, install into the exact Python interpreter used by Recap. The Prepare tab's **Publisher Setup…** button shows a ready-to-copy command using `sys.executable`; use that if `python` in PowerShell points to a different installation.

```powershell
python -m pip install -r youtube_publisher\requirements.txt
```

These dependencies are intentionally separate from the core application install.

Local **Prepare & Preview** requires the optional MCP/YouTube packages but does not require OAuth and makes no YouTube API call. OAuth client setup is required for upload and other YouTube API actions. **Publisher Setup…** checks the exact running Python, SDK/API dependencies, OAuth client-file path, and whether the separate captions-scope token exists locally, without reading credential contents or making a network request. The MCP server is started locally for each request. **Upload** first previews the manifest and then requires the user to confirm the exact title, video, timed SRT path/language/name, thumbnail, privacy, and review choices. Prepare forces the publisher's auto-upload bypass off and shows upload-percent progress while the server runs. The broader `youtube.force-ssl` scope is authorized before video bytes are sent because the publisher sets the spoken-audio language after insertion; the same scope also uploads a configured SRT.

**Publisher tools…** exposes optional follow-up actions: check processing status, retry/replace the thumbnail, upload a separate caption track, add the video to a playlist, or reconcile an interrupted upload. Each mutating follow-up action has a separate confirmation. Status/caption/playlist calls use the broader `youtube.force-ssl` OAuth scope. The Prepare upload flow uses one explicit **Upload now** confirmation for the video insert, spoken-audio-language update, and (when configured) Burmese caption insert. Playlist insertion remains a separate action. Reconciliation requires checking the correct channel in YouTube Studio first and either entering the found video ID or separately confirming no video was created.

## Google OAuth setup

1. In Google Cloud, create/select a project and enable YouTube Data API v3.
2. Create an OAuth client for a **Desktop app** and download its client JSON.
3. Keep the file out of Git. By default, put it at `youtube_publisher\secrets\client_secret.json`, or set `YOUTUBE_CLIENT_SECRETS_FILE` to its path. OAuth tokens are written locally under `youtube_publisher\.auth\` and are ignored by this package.
4. Video upload uses the `youtube.upload` scope, while setting `snippet.defaultAudioLanguage`, caption upload, playlist insertion, and status lookup use a separate token at `youtube_publisher\.auth\youtube_extended_token.json` and the broader `youtube.force-ssl` scope. Prepare requests this extended authorization before reserving or sending the video, so a declined scope cannot leave an uploaded video with no attempted language update or caption. YouTube warns that caption uploads require this scope; granting it may require a fresh consent.

The OAuth account/channel is selected in Google's consent flow. Before the first real upload, verify that it is the channel you intend to use. Do not paste OAuth client secrets or token files into prompts or commit them.

## Limit which local files the agent can upload

By default, only media under the repository's `jobs\` folder can be uploaded. To use another output folder, set `YOUTUBE_ALLOWED_ROOTS` to one or more absolute folders separated with `;` on Windows. The tool rejects media outside those roots. For example:

```powershell
$env:YOUTUBE_ALLOWED_ROOTS = 'E:\MyDev\Recap_python_Fork\recap-en-to-mm\jobs'
```

Prepare forwards only the publisher's documented configuration keys: `YOUTUBE_ALLOWED_ROOTS`, `YOUTUBE_ALLOW_PUBLIC_UPLOADS`, `YOUTUBE_ALLOW_SCHEDULED_PUBLICATION`, `YOUTUBE_CLIENT_SECRETS_FILE`, `YOUTUBE_PUBLISHER_DATA_DIR`, and `YOUTUBE_UPLOAD_LEDGER`. It ignores other `YOUTUBE_*` values that could be tokens and forces `YOUTUBE_AUTO_UPLOAD_ENABLED=false` for its own calls.

The manifest must make the review choices explicit: privacy status, made-for-kids setting, synthetic/altered-content decision, rights review, and AI-disclosure review. Leave the two nullable policy fields unset and the review booleans false until a person has actually decided them; the upload is blocked until the checklist is complete.

## Create and preview a manifest

Copy `youtube_publisher\example_manifest.json` to a job folder, replace the placeholder path/job key and metadata, and set the audience, rights, and AI-disclosure review fields honestly. Burmese is the default metadata language (`snippet.defaultLanguage=my`) and spoken-audio language (`snippet.defaultAudioLanguage=my`). In Prepare, the SRT generated under `SRT_for_upload` is discovered for the selected final video and added to the manifest with caption language `my`; the path and track name are shown for review. You may supply localized titles/descriptions under `localizations`. Keep titles and descriptions accurate; tags are optional and should not be keyword-stuffed.

The API's `snippet.defaultLanguage` describes the language used in title/description metadata. The separate `snippet.defaultAudioLanguage` describes spoken audio. YouTube's `videos.insert` writable-field list omits that field, so this publisher sets it after insertion with `videos.update(part=snippet)`. Although the update writable-field list also omits it, the YouTube API team confirmed the field can be included in an update; the publisher first reads the current snippet and carries its title, description, category, tags, and default metadata language into the update because snippet updates replace writable fields ([issue 585871891](https://issuetracker.google.com/issues/585871891)). The timed Burmese SRT is uploaded as its own caption track with its original timecodes retained; do not request YouTube auto-sync for this SRT. If a video is already complete, retrying the same manifest checks/fixes audio language and captions without sending the video again.

A preview is entirely local and makes **no YouTube API call**:

```powershell
python -m youtube_publisher.cli validate path\to\upload_manifest.json
```

The manifest's `privacy_status` must be explicit. The example uses `private`. Public upload is disabled unless `YOUTUBE_ALLOW_PUBLIC_UPLOADS=true`. Scheduled publication is disabled unless `YOUTUBE_ALLOW_SCHEDULED_PUBLICATION=true` and the manifest schedules a private video. A one-off upload also needs `--confirm-upload` unless you deliberately set `YOUTUBE_AUTO_UPLOAD_ENABLED=true` for a private/unlisted workflow.

```powershell
python -m youtube_publisher.cli upload path\to\upload_manifest.json --confirm-upload
```

The local upload ledger uses `idempotency_key` to return a previous success rather than repeat it. Video completion, spoken-audio language, and caption completion are handled independently. If the video is complete but the language update or caption insertion failed, retrying the same reviewed manifest reads the current snippet and caption tracks and repairs only missing stages; it never sends a second video. Before a caption insert, the publisher lists tracks for that video and reconciles a matching language/name, preventing a duplicate after an ambiguous response. If the track list itself cannot be checked, the caption stage is marked uncertain and no insert is attempted. If the SRT changes after an attempt, the publisher blocks an automatic replacement; review or update the track in YouTube Studio. If the video upload itself is ambiguous, the ledger blocks blind retries. Check the authorized channel in YouTube Studio, then use **Publisher tools… → Reconcile interrupted upload** or the MCP `reconcile_uncertain_upload` tool with the discovered video ID; only confirm no video was created after verifying that in Studio. A no-video reconciliation marks that exact request safe to retry but does not start the retry automatically.

## Agent/MCP use

This package uses the official Model Context Protocol Python SDK. The Prepare stdio client offers the latest supported legacy `initialize` protocol (`2025-11-25`) and validates the server's negotiated version before calling any tool; the v2 SDK can also serve the current discovery protocol to other MCP hosts. To inspect the tools locally, run from the repository root:

```powershell
mcp dev youtube_publisher\mcp_server.py
mcp run youtube_publisher\mcp_server.py
```

`mcp dev` opens the Inspector for testing; `mcp run` launches the file as a local stdio server for an MCP host. Run these from the repository root in the environment where the optional requirements were installed. The `mcp dev` Inspector needs `npx` on PATH. The agent tools are:

- `preview_upload`: validate and show the exact metadata and review blockers without network access.
- `upload_video`: upload after the manifest review gates and explicit `confirm_upload=true` (unless private/unlisted auto-upload is enabled); set/verify spoken-audio language and upload/reconcile `captions_path`; if the video is already complete, retry missing metadata/caption stages only.
- `get_video_status`: check processing and visibility; requests the optional extended scope.
- `set_custom_thumbnail`: upload a JPEG/PNG thumbnail after a confirmation argument.
- `upload_caption_track`: attach an SRT/VTT/etc. caption track after confirmation and with the extended scope.
- `add_video_to_playlist`: add to an explicitly named playlist after confirmation and with the extended scope.
- `reconcile_uncertain_upload`: resolve an interrupted upload only after checking the channel in Studio.

No Manus connector or OAuth authorization is created by this package. Register the local stdio command in your MCP host only after you have installed the optional dependencies and reviewed its executable path. The guide's sample installer edits Claude Desktop configuration, so it is not run by this package.

## What “monetization optimized” means here

This layer prepares factual metadata and supports policy review; it cannot promise reach, YPP acceptance, copyright clearance, or revenue. YouTube reviews channel-level originality and reused/inauthentic content separately from metadata. Movie recap footage and repeated templates need a real rights/policy review. The AI disclosure field is not automatically set from the fact that TTS was used; decide it using YouTube's current rules for realistic synthetic or meaningfully altered content. YouTube's Data API metadata reference documents `status.containsSyntheticMedia` and `status.selfDeclaredMadeForKids`.

The first layer does not yet query Analytics reports; a separate read-only performance tool can follow after its current OAuth scopes are configured. CTR should be inspected in YouTube Studio, and revenue data is available only where YouTube makes it available to the channel. If the channel is Myanmar-based, verify current YPP availability in Studio before making revenue assumptions; the official country list checked during planning did not include Myanmar and carries an older March 2022 notice.

Useful official references:

- [Videos: insert](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert)
- [Videos resource fields](https://developers.google.com/youtube/data/reference/rest/v3/videos)
- [Videos: update](https://developers.google.com/youtube/data/reference/rest/v3/videos/update)
- [YouTube upload guide](https://developers.google.com/youtube/v3/guides/uploading_a_video)
- [Thumbnails: set](https://developers.google.com/youtube/v3/docs/thumbnails/set)
- [Captions: insert](https://developers.google.com/youtube/v3/docs/captions/insert)
- [Captions: list](https://developers.google.com/youtube/data/reference/rest/v3/captions/list)
- [Captions implementation guide](https://developers.google.com/youtube/data/guides/implementation/captions)
- [PlaylistItems: insert](https://developers.google.com/youtube/v3/docs/playlistItems/insert)
- [YouTube channel monetization policies](https://support.google.com/youtube/answer/1311392?hl=en)
- [Disclosing use of GenAI content](https://support.google.com/youtube/answer/14328491?hl=en)
- [Thumbnail and title tips](https://support.google.com/youtube/answer/12340300?hl=en)
