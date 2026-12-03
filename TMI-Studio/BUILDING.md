# Building the Windows installer

Trend Mintt Studio ships as one per-user installer, `TrendMinttStudio-Setup-<version>.exe`.
A person downloads it, runs it, and opens **TMI Studio** from the Start menu or the desktop.
No Python install is required. The version is `tmi.__version__` in `tmi/__init__.py`.

The frozen app is a PyInstaller 6 onedir build (`TMI Studio.exe`, no console window) wrapped
by Inno Setup. PyInstaller fits this app: it already has a spec, and the process loads
pywebview, native FriBiDi, and the Playwright driver. Briefcase targets a different GUI stack.
Nuitka makes the native libraries and the dynamic imports harder to reproduce.

## What the installer contains

- Python 3.11 and the runtime dependencies in `packaging/requirements-freeze.txt`
- The Vite/React UI built into `tmi/web/dist`
- FFmpeg and FFprobe, copied from `PATH` into `tools\`
- Fonts, brand icon, config, docs, and skills
- Playwright's driver. Chromium is bundled when the build downloaded it, and otherwise
  downloaded on first browser use

SQLite and settings go to `%LOCALAPPDATA%\TrendMinttStudio` (`data\` and `.env`).
The installer does not write them into the install directory, and uninstall does not delete them.
The window listens on `127.0.0.1:8765` when that port is free, and on another free port when it is not.
A fixed port (`TMI_WEB_PORT` or `--port`) that is already taken stops startup with a dialog instead of switching silently.

`faster-whisper` is not in the installer. It pulls in PyTorch, several gigabytes, and is only
imported for offline speech-to-text. Voice mode reports it as unavailable. The app still opens.

## Build on Windows

Install the tools once:

```powershell
winget install --id Python.Python.3.11 --exact --source winget
winget install --id OpenJS.NodeJS.LTS --exact --source winget
winget install --id Gyan.FFmpeg --exact --source winget
winget install --id JRSoftware.InnoSetup --exact --source winget
```

Open a new terminal so `PATH` includes Python, Node, and FFmpeg. From `TMI-Studio`:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging\requirements-freeze.txt
.\.venv\Scripts\python.exe tools\build_windows_release.py
```

That builds the frontend, downloads Playwright Chromium into `packaging\playwright-browsers`
(a failed download does not fail the build), runs PyInstaller, assembles `dist-web-complete\TMI Studio`,
and compiles the installer.

Output:

- `releases\TrendMinttStudio-Setup-<version>.exe`
- `releases\TrendMinttStudio-Setup-<version>.exe.sha256`

Useful flags: `--skip-frontend` when `tmi\web\dist` is already built, `--skip-browsers` to leave
Chromium for the first launch. Check an assembled folder with:

```powershell
.\.venv\Scripts\python.exe tools\assemble_windows_release.py --check
```

## Cut a release

1. Set `__version__` in `tmi/__init__.py` to the new `X.Y.Z`.
2. Commit that change and merge it to `main`.
3. Tag the merge commit `vX.Y.Z` and push the tag. The tag must match the version, including the `v` prefix.

```powershell
git tag vX.Y.Z
git push origin vX.Y.Z
```

GitHub Actions (`.github/workflows/windows-installer.yml`) builds the installer on `windows-latest`.
Pushing the tag attaches these files to the GitHub Release for that tag:

- `TrendMinttStudio-Setup-X.Y.Z.exe` and its `.sha256`
- `TrendMinttStudio-Setup.exe` and its `.sha256` (same bytes, stable name)

Do not create the release by hand if the workflow is going to attach the files. The workflow
creates the release from the tag.

A website can link to the newest installer with:

```text
https://github.com/Clarifyy-Ai/trend-mintt-studio/releases/latest/download/TrendMinttStudio-Setup.exe
```

That URL only works after at least one `v*` release exists. The versioned file on the same release is:

```text
https://github.com/Clarifyy-Ai/trend-mintt-studio/releases/latest/download/TrendMinttStudio-Setup-X.Y.Z.exe
```

Pull requests and pushes to `main` upload the same files as a workflow artifact named
`TrendMinttStudio-Setup-<version>`. They do not publish a Release.

## CI pins

FFmpeg is the gyan.dev 9.1 essentials build
(`ffmpeg-9.1-essentials_build.zip`, sha256
`b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd`).
Inno Setup 6 comes from Chocolatey. Python is 3.11.

## Known limits

- This repository's Linux checkout cannot produce the Windows installer. The GitHub Actions
  workflow is the build that matters.
- The executable is unsigned. Windows SmartScreen will warn until a certificate is added.
  The in-app updater refuses a bad Authenticode signature and, unless
  `TMI_UPDATE_REQUIRE_SIGNATURE=1`, still allows an unsigned installer after the `.sha256` sidecar matches.
- Offline speech-to-text (`faster-whisper`) is not bundled.
- If Chromium was not bundled and the first download fails, browser tools show the reason and
  the rest of the app keeps running. Set `TMI_SKIP_BROWSER_SETUP=1` to skip the background download.
- Two copies can run at once. The second one moves off port 8765 when that port is taken.
