# TMI Studio installer

Per-user Inno Setup installer (no admin). Installs to `%LOCALAPPDATA%\Programs\TMI Studio`,
adds a Start Menu shortcut and a Desktop shortcut (selected by default; that page
can turn the desktop icon off). User data in
`%LOCALAPPDATA%\TrendMinttStudio` is never touched by install or uninstall.

## Build

See `BUILDING.md` for the full local and CI steps. The short version:

1. Install Python 3.11, Node.js, FFmpeg and Inno Setup 6.
2. Run `.venv\Scripts\python.exe tools\build_windows_release.py`
3. Output: `releases\TrendMinttStudio-Setup-<version>.exe`

The builder refuses an incomplete release folder. Chromium is copied in when
`packaging\playwright-browsers` contains a Playwright Chromium build. If it
does not, the installed app downloads Chromium on first browser use into
`%LOCALAPPDATA%\TrendMinttStudio\ms-playwright` and still opens if that download fails.

## Updating

1. Bump the application version, then rebuild and assemble the release folder.
2. Rebuild the exe and the installer, publish the new `TrendMinttStudio-Setup-X.Y.Z.exe`.
3. Users run the new installer over the old one: the fixed `AppId` makes it an in-place
   upgrade (close TMI Studio first). Settings and data are preserved.

`update.bat` is for a Git source checkout, not this installer. The installed
application has no automatic update check; download and run a new installer
when one is available.
