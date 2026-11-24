# TMI Studio 0.6.0 Windows installer verification (2026-11-24)

## Toolchain
- `winget install --id JRSoftware.InnoSetup --exact --source winget --accept-package-agreements --accept-source-agreements` -> Inno Setup 6.7.3 installed (hash verified).
- ISCC: `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe` (found automatically by tools/build_installer.py).

## Build
1. `.venv\Scripts\python.exe -m PyInstaller "TMI Studio.spec" --noconfirm --distpath dist-web --workpath build-web` (~11 min, rc 0)
2. `.venv\Scripts\python.exe tools\assemble_windows_release.py --replace` -> previous folder renamed (not deleted) to
   `dist-web-complete\TMI Studio.prev-20261124-170102`; new package verified (7 required files, ffmpeg/ffprobe version checks, no secrets).
3. `.venv\Scripts\python.exe tools\build_installer.py` -> `releases\TMI-Studio-Setup-0.6.0.exe`
   - Size: 183,474,835 bytes (175 MB); SHA-256 `8894636fb98e3998768f2f7acebd90471f39fe96a025fa270265fba147b681f8`

## Install test (isolated)
- Owner data `%LOCALAPPDATA%\TrendMinttStudio` (6 files): SHA-256 snapshot taken and a full copy backed up to the session scratchpad before testing.
- No prior TMI Studio install existed (no uninstall registry key for AppId 6D3A0F2E..., no Start Menu group).
- `TMI-Studio-Setup-0.6.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="<scratch>\TMIStudioTest" /TASKS=""` -> rc 0, ~2 min, 626 MB installed.
- Start Menu: `%APPDATA%\Microsoft\Windows\Start Menu\Programs\TMI Studio\TMI Studio.lnk` and `Uninstall TMI Studio.lnk` created.
- Launched installed exe with `TMI_DATA_DIR`/`TMI_ENV_FILE` pointing to a temp folder, `TMI_WEB_PORT=8771`, `TMI_WEB_HEADLESS=1`, `TMI_UPDATE_DIR=<temp folder with dummy TMI-Studio-Setup-0.6.1.exe>` (port checked free first).
  - `/api/health` ok (mode mock); with session cookie from `GET /`: `/api/settings` 200, `/api/diagnostics` 200, `/api/timelines` 200, `/api/update` 200 (reported 0.6.1 available).
  - Static: app.js, update.js, diagnostics.js, index.html 200; logo `/static/brand/logo.png` and `favicon.ico` 200.
  - Diagnostics: ffmpeg and ffprobe available (bundled `tools\`, ffmpeg 9.1 gyan.dev build).
  - App data written only to the temp folder (`studio.db`).
- Note: an unrelated process was listening on 127.0.0.1:8765; the probe now refuses busy ports.

## Upgrade test
- Same installer run again over the existing install (same flags) -> rc 0; relaunch: health ok, settings/diagnostics/timelines 200.

## Uninstall
- `unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` -> rc 0; install folder removed, Start Menu group removed, uninstall registry key removed.
- Temp user data (`studio.db`) preserved. Owner `%LOCALAPPDATA%\TrendMinttStudio` SHA-256 snapshot identical before/after.

## Changes made
- `tools/assemble_windows_release.py`: `--replace` renames an existing release to `<name>.prev-<timestamp>` (never deletes).
- `desktop_web.py`: optional `TMI_WEB_PORT`, `TMI_WEB_HEADLESS=1`; does not create %LOCALAPPDATA%\TrendMinttStudio when both data overrides are set.
- `tmi/webapp.py`: `--headless` (serve only).
- Updater: `tmi/updater.py`, `tmi/web/routes_update.py` (`GET /api/update`, `POST /api/update/launch`), `tmi/web/static/update.js`
  ("Check for updates" chip in Settings tabs; confirm dialog before launching). One script line in index.html, one include_router line in server.py.
  Only reads `TMI_UPDATE_DIR`; file name must match `TMI-Studio-Setup-X.Y.Z.exe`, be a plain file directly in that folder, and be newer than the running version. No internet download.
- Tests: `tests/test_updater.py` (12), `tests/test_windows_package.py` (+2). 16 passed.
