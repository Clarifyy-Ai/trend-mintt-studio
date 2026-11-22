# API setup

Checked against the vendors' own pages on **2026-11-20**. Model ids move. Run `python -m tmi providers` and confirm an id with the vendor before you spend. Estimates that are not copied from a price table are local safety caps in `tmi/config.py`, not invoices.

Put keys in `.env` only, through `tmi configure` or Settings. Do not paste them into chat logs.

Default mode is `mock`. A live call also needs:

- `TMI_PROVIDER_MODE=live`
- a granted spend approval whose amount covers the estimate
- room in `TMI_BUDGET_USD`
- `TMI_ALLOW_LIVE_RUN=1` before `episode run --mode live`

## OpenAI

- Docs: https://developers.openai.com/api/docs/models/gpt-6.2-astra
- Model id used here: `gpt-6.2-astra`
- Endpoint: `POST https://api.openai.com/v1/chat/completions`
- That page lists Chat Completions as supported. Text rates on the page that day: input $8 / 1M tokens, output $40 / 1M. Cache and long-context multipliers are not applied.
- The deprecations page listed `gpt-5` and `gpt-4.1` as deprecated. They are not the default.
- Key: `OPENAI_API_KEY`

## Gemini

- Text model: `gemini-3.8-flash`, listed on https://ai.google.dev/gemini-api/docs/deprecations with no shutdown date (release 2026-09-02).
- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent`
- Confirm with `GET https://generativelanguage.googleapis.com/v1beta/models` before spending. The generateContent method is documented at https://ai.google.dev/api/generate-content
- Images: Imagen models shut down on 2026-08-17. The image guide (https://aistudio.google.com/docs/image-generation) names `gemini-nano-banana-2.1` as the replacement. A generated frame is an illustration, not a photograph.
- Video: Veo 3.1 preview ids shut down on 2026-10-22. The Omni guide (https://aistudio.google.com/docs/omni) shows `gemini-omni-1.2-flash` via the Interactions API. This client posts `{"model","input"}` to `https://generativelanguage.googleapis.com/v1beta/interactions`. If Google changes that body, the call fails in the open. No MP4 is invented.
- Key: `GEMINI_API_KEY` sent as `x-goog-api-key`

## ElevenLabs

- Speech with timestamps: `POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps`  
  https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps
- Owner default: Bharadwaj, voice id `RoLT1qx7XJRXxWSIG5hS`, model `eleven_v4`. Always approve and listen to a paid 30-second preview before long narration. Final narration is assembled at 1.05x with pitch preserved.
- Music: `POST https://api.elevenlabs.io/v1/music` with `model_id=music_v2_5` and `force_instrumental=true`.  
  https://elevenlabs.io/docs/api-reference/music/compose  
  `music_v1` is deprecated (removal 2027-01-31). The compose call returns audio, not word timestamps. Timestamps in this desk come from the speech endpoint.
- Sound effects: `POST https://api.elevenlabs.io/v1/sound-generation` with `eleven_text_to_sound_v3`.  
  https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert  
  `eleven_text_to_sound_v2` is deprecated (removal 2027-03-01). That page does not document word timestamps. Duration must be 0.5–30 seconds.
- Key header: `xi-api-key`

## Tavily

- `POST https://api.tavily.com/search` with `Authorization: Bearer`
- https://docs.tavily.com/documentation/api-reference/endpoint/search
- Hits are stored as returned. Nothing is added.

## Serper

- `POST https://google.serper.dev/search` and `/images` with header `X-API-KEY`
- Vendor site: https://serper.dev
- A non-200 is an error, not an empty fact list.

## Wikimedia Commons

- `GET https://commons.wikimedia.org/w/api.php` (Action API)
- https://commons.wikimedia.org/wiki/Commons:API/MediaWiki
- Licence text is taken from `extmetadata` when it is present. A missing licence stays null. Creative Commons is not assumed.
- Free of charge, and still behind an approval so a live run does not surprise you with a request.
- User-Agent: `TMIStudio/0.1 (local documentary desk; owner-operated)`

## Kling

Official API, not a scrape.

- `POST https://api-singapore.klingai.com/text-to-video/kling-4.0`
- https://kling.ai/document-api/api/video/4-0/text-to-video.md
- Poll: `GET https://api-singapore.klingai.com/tasks?task_ids=`
- The client returns the task id. It does not invent an MP4 if the task fails.
- Key: `KLING_API_KEY` as a bearer token.

## Runway

Official API.

- `POST https://api.dev.runwayml.com/v1/text_to_video`
- Header `X-Runway-Version: 2024-11-06` is required.
- https://docs.dev.runwayml.com/api.md
- Model `gen4.5`. Text-to-video ratio `1280:720` or `720:1280`. Duration 2–10.
- Poll `GET /v1/tasks/{id}`. Credit prices are not in that file, so the USD figure is a local cap.
- Key: `RUNWAY_API_KEY` (`RUNWAYML_API_SECRET` in Runway's own docs). This desk reads `RUNWAY_API_KEY`.

## YouTube Data API v3

- `videos.insert`: https://developers.google.com/youtube/v3/docs/videos/insert
- Resumable upload: `POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status`
- If `privacyStatus` is omitted, YouTube's own docs say the default is **public**. This command never omits it. The JSON contains the literal `private`.
- Scope: `https://www.googleapis.com/auth/youtube.upload`
- Token refresh: `POST https://oauth2.googleapis.com/token` with `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, and `YOUTUBE_REFRESH_TOKEN`. Or set `YOUTUBE_ACCESS_TOKEN` for a token you already have.
- Command: `python -m tmi youtube-upload EPISODE --privacy private --approval APPROVAL_ID`
- Any other privacy value raises before a socket opens. No credentials also raises before a socket opens.

## Manual import

When a vendor has no key, or the call fails, or you already have the file:

```bash
python -m tmi import EPISODE --kind narration --file take.wav --licence "Your words" --source "Where it came from"
python -m tmi source add EPISODE --title "..." --url "https://..." --licence "..." --note "I read this page"
```

An owner-attested source is stored with `independently_verified_by_software: false`. It does not flip `publish_ready` by itself.
