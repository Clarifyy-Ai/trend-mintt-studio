# TMI Studio installer

Per-user Inno Setup installer (no admin). Installs to `%LOCALAPPDATA%\Programs\TMI Studio`,
adds a Start Menu shortcut and an optional Desktop shortcut. User data in
`%LOCALAPPDATA%\TrendMinttStudio` is never touched by install or uninstall.

## Build

1. Build the app exe so `dist-web\TMI Studio\TMI Studio.exe` exists.
2. Install Inno Setup 6 once (not done automatically):
   `winget install --id JRSoftware.InnoSetup --exact --source winget`
3. Run `.venv\Scripts\python.exe tools\build_installer.py --version 0.5.0`
4. Output: `releases\TMI-Studio-Setup-0.5.0.exe`

`assets`, `brand`, `config`, `docs`, `tools` are taken from the web build; any missing
folder is filled from `dist-v0414\TMI Studio 0.4.8\`.

## Updating

1. Bump the version (`--version X.Y.Z`; default in `TMIStudio.iss` too).
2. Rebuild the exe and the installer, publish the new `TMI-Studio-Setup-X.Y.Z.exe`.
3. Users run the new installer over the old one: the fixed `AppId` makes it an in-place
   upgrade (close TMI Studio first). Settings and data are preserved.

There is no automatic update check yet; a future one should compare the running version
with a published latest-version file and point the user to the new installer.
