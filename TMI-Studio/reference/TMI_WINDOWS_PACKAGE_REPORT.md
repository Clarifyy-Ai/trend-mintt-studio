# TMI Studio v0.6.0 Windows package check

Checked on Windows 11, Python 3.11.16, FFmpeg/FFprobe 9.1.

## Changes made

- Kept both launch paths: bare `run_tmi.bat` opens the original Tk interface;
  `run_tmi.bat web` opens the modern FastAPI/pywebview interface.
- Added `tools/assemble_windows_release.py`. It creates a separate
  `dist-web-complete/TMI Studio` folder from the PyInstaller build, current
  source resources, and the installed FFmpeg/FFprobe binaries. It checks
  required files, runs binary version checks, compares copy hashes, and rejects
  owner credential files and databases.
- Changed the Inno Setup builder to accept only that validated folder. Removed
  the silent fallback that mixed old v0.4.8 folders into a v0.6 installer.
- Included the installer source in source archives. Fixed `update.bat` to detect
  the parent Git checkout and stop when the pip upgrade fails.

## Evidence

- Original `dist-web/TMI Studio` contained the EXE and fonts, but its `tools`
  directory was empty and `libfribidi-0.dll` was missing.
- The older v0.4.8 FFmpeg/FFprobe copies and the installed FFmpeg 9.1 binaries
  had identical SHA-256 hashes. The assembled release uses the installed copies.
- `tools/assemble_windows_release.py --check`: passed; all seven required paths
  present, FFmpeg and FFprobe responded to `-version`, no private files found.
- `tests/test_windows_package.py`: 2 passed.
- `run_tmi.bat doctor`: exit code 0; Python, FFmpeg, FFprobe, Telugu shaping and
  brand checks passed. This source command used mock settings and no paid APIs.

## Not yet verified

- The assembled EXE has not been launched and visually checked in this pass.
- Inno Setup `ISCC.exe` is not installed here, so no installer was built or
  tested. A clean install, upgrade, uninstall and rollback remain unverified.
- Playwright Chromium is installed separately and is not included in the
  installer. Browser readiness requires its own verification.
- The raw `dist-web/TMI Studio` folder is incomplete; use the assembled folder
  for package testing.
