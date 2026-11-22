# Historical first-build acceptance

This is the acceptance record for the original mock build. Its statements about
missing logos, fixed Short duration, and unavailable handoff files are historical.
For current capabilities and remaining production blockers, see
`IMPLEMENTATION_STATUS.md` and run `python -m tmi doctor`.

The owner's spec file, production protocol, master prompt, Episode 001 scripts, QC report, and logo PNGs were not mounted on the build machine. See `reference/INPUTS_NOT_MOUNTED.md`. The 20 checks below are the ones this repository runs. They follow the task that was readable here. They are not a transcription of the unread spec.

## What was run

On this machine, with no API keys:

- `.venv/bin/python -m pytest -q` after `./setup.sh`: **16 passed in 47.47s** (Python 3.12.3, Pillow 13). Tests use fake HTTP transports. None of them call a vendor. One of the 16 is the full Jagannath film (`tests/test_e2e_jagannath.py`). One is a 1-second FFmpeg clip. The rest are gates, request shapes, the job lanes, and the CLI.
- `python -m tmi episode run jagannath-temple --topic "Jagannath Temple, Puri" --mode mock --approve-visuals`
- Result printed by that command: `qc 20/20 publish_ready=False`
- `ffprobe` on `renders/long.mp4`: 1920×1080, h264, audio, duration 630.02 seconds.
- Six shorts, each 1080×1920, 36 seconds, with audio.
- Three thumbnails, 1280×720.
- FFmpeg decoded frames from the long film and from short 01. Those frames are in the build artifacts.

## The 20 checks

| Id | What it checks |
| --- | --- |
| C01 | Episode topic is Jagannath Temple |
| C02 | Mock research has `retrieved: false`, an empty result list, and no URL |
| C03 | The script contains Telugu letters |
| C04 | Every claim is unverified, or points at a source id that is actually stored |
| C05 | Scene durations sum to between 600 and 720 seconds |
| C06 | Master format is 1920×1080, 16:9 |
| C07 | Narration audio is within 1.5 seconds of the film and the cue file is marked as an estimate, not ASR |
| C08 | Music licence text is exactly `none — local tone, not a music licence` |
| C09 | Contact sheet file exists |
| C10 | An unapproved episode cannot encode, and this film's grant is timestamped before the file |
| C11 | A paid call with no approval does not touch the transport |
| C12 | A paid call over budget does not touch the transport |
| C13 | The long file is playable, 1920×1080, has audio, and is 10–12 minutes |
| C14 | Five or six shorts, each 1080×1920, 15–60 seconds, with audio |
| C15 | At least two thumbnails are 1280×720 |
| C16 | Metadata is private, says not publish-ready, and has no URL and no "according to" |
| C17 | Mock ledger total is $0 and covers research, voice, visuals, music, render, thumbnails |
| C18 | The episode folder has no secret-shaped strings and no `.env` |
| C19 | YouTube upload rejects non-private, and private-without-credentials does not touch the transport |
| C20 | A chat job finishes while a production job is still running, and the package folder holds the film, shorts, thumbnails, script, and metadata |

`publish_ready` is false. That is a pass, not a miss. The package says it is an unverified draft.

## Real

- Python package, CLI, and Tk desktop window.
- SQLite job queue with two lanes. Chat does not wait on the render thread.
- Approval gate and budget gate. Tests watch a fake transport and count zero calls when the gate refuses.
- FFmpeg assembly of a playable 10 minute 30 second 1920×1080 file, six vertical shorts, and thumbnails.
- Telugu drawn with Noto Sans Telugu. English drawn with DejaVu.
- YouTube client that sends `privacyStatus: private` and refuses anything else before the network.
- Provider clients for the endpoints listed in `docs/API_SETUP.md`, checked on 2026-11-20.
- Manual import that requires a licence note.
- `.env` only for secrets. Masking in the window and in logs.

## Mock, on purpose

- Research returns no sources.
- The script is a local template, not a model reply.
- Voice, music, and effects are generated tones. Licences say so.
- Stills are drawings. They are not photographs of the temple and not Imagen, Kling, or Runway output.
- Agent chat in the default mode is labeled mock.
- Ledger amounts for those stages are $0.

## Not done, and not pretended

- The Episode 001 Python scripts were not in the tarball path, so `tmi/render.py` is not a port of them.
- The logo PNGs were not in the upload. Frames draw "TMi" until you add `brand/TMi_logo_white_transparent.png` or `brand/TMi_logo_original.png`.
- No live call to OpenAI, Gemini, ElevenLabs, Tavily, Serper, Commons, Kling, Runway, or YouTube was made. There were no keys. Provider tests assert request shape against a fake transport.
- `episode run --mode live` does not silently spend. It requires `TMI_ALLOW_LIVE_RUN=1`, and the template runner still will not fire a fan of paid calls by itself.
- Telugu on ElevenLabs `eleven_v3` is not confirmed by a language table this build fetched. `eleven_multilingual_v2`'s table does not list Telugu.
- Imagen and Veo ids are shut down. The clients target `gemini-nano-banana-2.1` and `gemini-omni-1.2-flash` as those guides say. The Interactions request body is the shape the Omni guide shows (`model` and `input`). It was not executed against Google.
- Kling and Runway official APIs exist and the clients match the pages fetched on 2026-11-20. They were not called.
- `setup.bat`, `run_tmi.bat`, and `update.bat` were written for Windows and were not executed here. `setup.sh` was executed on Linux.
- This VM's Python is 3.12.3. The code stays on the 3.11 language surface (`requires-python >= 3.11`).

## Frame notes

The long-film frame shows "UNVERIFIED DRAFT · not a photograph", the scene title, and a Telugu line. The short frame is a vertical card so the Telugu line is not cropped off a 16:9 center cut. The thumbnail reads "జగన్నాథ ఆలయం" and "Unverified Telugu draft".
