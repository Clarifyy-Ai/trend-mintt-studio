# Troubleshooting

## setup.bat says Python 3.11 is required

Install Python 3.11 or newer from python.org and tick the py launcher. Then open a new terminal and run `py -3.11 --version`. The code runs on 3.11 and on 3.12. This Linux machine had 3.12.3, so `setup.sh` used that. `setup.bat` accepts 3.11 or newer.

## FFmpeg was not found

Install FFmpeg and make sure both `ffmpeg` and `ffprobe` are on PATH. Restart the terminal after you install them. `python -m tmi doctor` should print both paths.

## Telugu looks like empty boxes

The film draws Telugu with `assets/fonts/NotoSansTelugu-Regular.ttf` and English with `assets/fonts/DejaVuSans.ttf`. Both files ship in the repo. If a frame shows boxes, the font file is missing or Pillow cannot read it. The window uses the family name "Noto Sans Telugu" for the chat transcript. On Windows, install Noto Sans Telugu or the chat may fall back to a font without Telugu.

## The window does not open

`run_tmi.bat` needs the virtual environment from `setup.bat`. On Linux, `./run_tmi.sh` needs a display. A missing Tk install shows `No module named tkinter`. On Debian or Ubuntu that package is `python3-tk`.

## episode run stops with needs_approval

That is the gate. The contact sheet is written and the long file is not. Approve in the window, or run again with `--approve-visuals` if you have looked at the stills and you mean to encode.

## A paid call did nothing

Mock mode refuses before the socket. Live mode still needs a granted spend approval and budget room. The error says which check failed. No paragraph or picture is filled in after a refusal.

## Budget exceeded

`TMI_BUDGET_USD` is a local cap. Mock rows are $0 and do not consume it. A live estimate that would pass the cap is refused before the request. Raise the budget in Settings if you intend the spend, or deny the approval.

## YouTube upload was refused

The flag must be exactly `--privacy private`. `Public`, `unlisted`, and a missing flag are errors. Without `YOUTUBE_ACCESS_TOKEN` or the refresh-token trio, the command stops before the upload URL is called. `videos.insert` defaults to public if the field is omitted. This client never omits it.

## The film is a tone, not a voice

That is the mock voice stage. It is labeled in `audio/licences.json` and in the timestamps file (`estimated_even_split_not_asr`). Import a real take, or grant an ElevenLabs call. The configured live default is Bharadwaj on `eleven_v4`; listen to the paid 30-second preview before approving full narration.

## publish_ready stays false

The mock package has no retrieved sources. That flag stays false until claims are tied to sources that were actually stored. An owner-attested source is marked `independently_verified_by_software: false`. The software does not flip the flag on a hunch.

## git pull failed in update.bat

The script uses `git pull --ff-only`. If you have local commits that diverged, pull will stop. Resolve that in git, then run `update.bat` again. It will not force-push.

## Logs showed a key

They should not. `tmi.redact` masks known key shapes and any secret loaded from settings. If you see a raw key, do not commit the log, rotate the key, and file the path that printed it. `data/studio.log` is gitignored.
