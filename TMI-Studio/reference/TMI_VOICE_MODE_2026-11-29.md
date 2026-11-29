# TMI Studio — Hands-free Voice mode (2026-11-29)

## How to use
1. Open the app (desktop window opens the React UI at `/app/`; the legacy UI at `/` has the same feature).
2. Click **🎙 Voice mode** next to Send. A status panel appears (bottom-right): Listening / Hearing you / Transcribing / Working / Speaking / Paused.
   - First time only: the free offline speech model (faster-whisper **small**, ~470 MB) downloads to
     `%LOCALAPPDATA%\TrendMinttStudio\data\models\whisper\small` with a progress bar. (Already downloaded on this PC.)
3. Just talk. ~1.2 s of silence ends your sentence; it is transcribed locally, sent to the Auto agent, the reply appears and is spoken.
   Then it listens again.
4. **Talk over it** to interrupt the voice (barge-in). Say **"stop"** / **"ఆపు"** to cancel the current run.
5. **Ctrl+Space** = push-to-talk (hold, speak, release) — works with Voice mode on or off.
6. Microphone picker in the panel. Clear messages for missing / denied / busy microphones.

## Approvals by voice
- Every approval card is read aloud in full.
- **Paid** calls: you must say the exact amount shown, e.g. **"approve 4 cents"** (also "approve four cents", "approve $0.04").
  "yes" / "approve" alone is refused and the app tells you the phrase. Sub-cent estimates round up to "1 cent".
- **Confirm** cards (post/send/delete/patch/connector): "approve", "yes do it", "go ahead", "అవును", "సరే" — only accepted
  after the card has been read completely (if you interrupt the reading, it re-reads first).
- Deny: "deny", "no", "cancel", "వద్దు", "కాదు" — a refusal word always wins ("no, don't approve").
- **Passwords / OTPs / API keys are never taken by voice.** When the agent asks for a key or the browser password/OTP
  handoff appears, voice says "Please type it in the box" and pauses listening until it is submitted or cancelled.

## Speech output
- English: free Windows SAPI voice (no paid call, ever, from Voice mode).
- Telugu replies: shown on screen; the app says (in English) that Telugu speech needs ElevenLabs. Optional checkbox in the
  panel "Speak Telugu replies with ElevenLabs" — only used if an ElevenLabs key exists, and each use shows a paid approval
  that must be answered with the amount phrase.
- Markdown/code is stripped; long replies are cut at ~1500 chars ("the rest is on screen").

## Implementation
- `tmi/web/static/vad.js` — energy VAD (adaptive noise floor, 250 ms min speech, 1.2 s silence, 30 s max, boost x2.5 while
  speaking for barge-in) + 16 kHz WAV encoder. No libraries/CDN.
- `tmi/web/static/voice_mode.js` — the loop, panel, PTT, barge-in, voice approvals; loaded by both UIs
  (`tmi/web/static/index.html`, `frontend/index.html` → rebuilt `tmi/web/dist`).
- Hooks: legacy `app.js` (`window.TMIVoiceHook` run/pending/done/card + `window.TMIApp.sendVoice`), React `frontend/src/screens/Chat.tsx` (same hooks).
- `tmi/tools/voice_mode.py` — command parsing (`interpret`), card speech, model download/cache/status, cached CPU int8
  WhisperModel, auto language limited to en/te.
- `tmi/web/routes_voice_mode.py` — `/api/voice/mode/{status,prepare,interpret,card,speak}`. STT uses the existing
  `/api/voice/transcribe` (local-first when "prefer local" is on, the default).
- `tmi/webapp.py` `allow_local_microphone` — grants WebView2 microphone permission to the app's own `http://127.0.0.1:<port>`
  origin only (port changes per launch, so the default prompt would appear every launch).

## Verified for real (free)
- faster-whisper 1.x installed in `.venv`; small model downloaded (464 MB) to the data dir.
- SAPI-generated English WAV → local STT: "Please approve 4 cents and then search the web for today's weather in Hyderabad."
  transcribed exactly; via the HTTP endpoint "What can you do for me today?" exact, provider=local, language=en.
- Desktop pywebview/WebView2 window (real launch): permission hook installed, `getUserMedia` succeeded with no prompt, 3 audio inputs.
- Browser pane (test server, keys hidden, mock mode): Voice mode button + panel render in both UIs; mic-denied error shown;
  spoken text → Auto chat → reply → SAPI audio played; voice approval rules (amount, read-first, secret pause) exercised via hooks.
- Tests: `tests/test_voice_mode.py` (46): parsing incl. Telugu words + amount rule, password/OTP never accepted, VAD
  segmentation run in node on the real `vad.js`, endpoints, model-prepare progress, real local STT on SAPI audio.

## Limits / not verified
- Live microphone speech end-to-end (a person talking into the mic) was not exercised by automation; VAD thresholds may need
  tuning for noisy rooms.
- CPU speed on this PC: ~10–12 s to transcribe a 5 s clip with "small" (first call ~20–30 s incl. model load). For faster
  replies set `TMI_LOCAL_WHISPER_MODEL=base` (lower accuracy, Telugu weaker).
- Telugu STT not tested with real Telugu audio (no Telugu SAPI voice offline on this PC); whisper small supports Telugu but
  accuracy is modest.
- Wake word "Hey Mintt" skipped: continuous local transcription of short windows costs ~10 s CPU per window here — not cheap.
  Use the Voice mode toggle or Ctrl+Space.
- If cloud STT is preferred (prefer_local off + live key), Voice mode refuses the paid transcription and asks you to turn
  "Prefer local" back on.
