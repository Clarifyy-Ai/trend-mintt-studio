# Release checklist — 0.7.0

Verified in this change set, and what still needs a person on Windows.

## Verified without a Windows desktop

- Version is `0.7.0` in `tmi/__init__.py`, `pyproject.toml`, and the Inno Setup default.
- Unit tests cover a corrupt `studio.db` (the file is renamed, not deleted), schema-upgrade detection, the single-instance lock, onboarding state, the local self-test, and GitHub Release asset selection.
- The React app typechecks and the production frontend build succeeds.
- The existing installer workflow on `windows-latest` is unchanged apart from the version it reads from the app. A pull request runs that workflow. This checklist does not claim that run has finished.

## What the Windows CI job actually does

It installs Python 3.11, Node, Inno Setup, and pinned FFmpeg, freezes the app, and compiles `TrendMinttStudio-Setup-<version>.exe`. It does not install the result, click through the welcome screens, or open a project.

## Still needs a person on Windows

- Install `TrendMinttStudio-Setup-0.7.0.exe`, launch it from the Start menu and the desktop icon, and confirm no console window appears.
- Complete the welcome screens, save a key, and confirm the key is in Windows Credential Manager and not in a file you can open as plain text from the install folder.
- Confirm `%LOCALAPPDATA%\TrendMinttStudio\data\studio.db` is created and that a second launch does not create a second window.
- Put a junk file at `studio.db`, start the app, and confirm the junk file was renamed and the new window opens.
- Upgrade an existing 0.6.0 profile and confirm episodes are still listed and a zip appeared under `backups`.
- Open Help and the logs folder from the error-free Help page.
- Disconnect the network, use Check for updates, and confirm the app stays open and says GitHub could not be reached.
- With the network on, confirm Check for updates reports the GitHub Release version and does not run an installer until Download and Install are clicked.
- Render a short mock episode and confirm the bundled `ffmpeg.exe` is the one in the log.
- Trigger a browser tool once and confirm Chromium either opens or shows a clear download error without closing the app.

## Integrations in 0.7.0

- OpenAI and Gemini key checks are real HTTP calls behind an injected transport. CI uses a fake transport, not a live key.
- ElevenLabs voice list, agent list, and signed-URL request are implemented. The microphone conversation is not.
- Supabase syncs one JSON table. It does not replace `studio.db`.
- The generic REST connector is one base URL and two methods, with a confirm step. It does not import an OpenAPI file.
- Video plans are unit-tested without FFmpeg. A real export still needs the Windows installer and a file in the data folder.

## Not in this build

- Code signing. SmartScreen will warn.
- `faster-whisper` / PyTorch.
- An automatic download that runs the installer with no click.
