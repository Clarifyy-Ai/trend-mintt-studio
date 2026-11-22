# TMI Studio installer

Per-user Inno Setup installer (no admin). Installs to `%LOCALAPPDATA%\Programs\TMI Studio`,
adds a Start Menu shortcut and an optional Desktop shortcut. User data in
`%LOCALAPPDATA%\TrendMinttStudio` is never touched by install or uninstall.

## Build

1. Build the app exe so `dist-web\TMI Studio\TMI Studio.exe` exists.
2. Run `.venv\Scripts\python.exe tools\assemble_windows_release.py` to create
   and validate `dist-web-complete\TMI Studio`. This includes the current
   assets, branding and FFmpeg/FFprobe binaries detected on PATH. It does not
   copy credentials, databases, or owner media.
3. Install Inno Setup 6 once (not done automatically):
   `winget install --id JRSoftware.InnoSetup --exact --source winget`
4. Run `.venv\Scripts\python.exe tools\build_installer.py --version 0.6.0`
5. Output: `releases\TMI-Studio-Setup-0.6.0.exe`

The builder refuses an incomplete release folder. Playwright's Chromium browser
is a separate one-time dependency and is not included in this installer.

## Updating

1. Bump the application version, then rebuild and assemble the release folder.
2. Rebuild the exe and the installer, publish the new `TMI-Studio-Setup-X.Y.Z.exe`.
3. Users run the new installer over the old one: the fixed `AppId` makes it an in-place
   upgrade (close TMI Studio first). Settings and data are preserved.

`update.bat` is for a Git source checkout, not this installer. The installed
application has no automatic update check; download and run a new installer
when one is available.
