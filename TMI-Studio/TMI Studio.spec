# -*- mode: python ; coding: utf-8 -*-
# Windowed onedir build. Console stays off so double-clicking the shortcut
# does not open a terminal. Build with tools/build_windows_release.py.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
DIST_INDEX = ROOT / "tmi" / "web" / "dist" / "index.html"
if not DIST_INDEX.is_file():
    raise SystemExit(
        f"Frontend build missing: {DIST_INDEX}\n"
        "From TMI-Studio/frontend run: npm ci && npm run build"
    )

hiddenimports = []
for pkg in ("tmi", "pipeline", "uvicorn", "fastapi", "starlette", "multipart",
            "numpy", "PIL", "sqlalchemy", "alembic", "webview"):
    hiddenimports += collect_submodules(pkg)

for pkg in ("playwright", "pywinauto", "winrt", "multipart", "pystray", "httpx", "keyring"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception as exc:  # optional or namespace packages
        print(f"note: collect_submodules({pkg}) skipped: {exc}")

for mod in (
    "clr", "clr_loader", "pythonnet", "yaml", "pymupdf", "docx", "openpyxl", "pptx",
    "multipart", "httpx", "keyring", "pydantic",
    "fpdf", "uharfbuzz", "mss", "pystray", "tkinter", "tkinter.messagebox",
    "winrt.windows.media.ocr", "winrt.windows.graphics.imaging",
    "winrt.windows.storage.streams", "winrt.windows.globalization",
    "winrt.windows.foundation", "winrt.windows.foundation.collections",
    "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on", "websockets",
):
    try:
        __import__(mod)
    except Exception as exc:
        print(f"optional import {mod}: {exc}")
    else:
        hiddenimports.append(mod)

datas = [
    ("tmi/web/static", "tmi/web/static"),
    ("tmi/web/dist", "tmi/web/dist"),
    ("tmi/store/migrations", "tmi/store/migrations"),
]
datas += collect_data_files("webview")
datas += collect_data_files("playwright")
for pkg in ("certifi", "tzdata"):
    try:
        datas += collect_data_files(pkg)
    except Exception as exc:
        print(f"data files {pkg}: {exc}")

try:
    import playwright
    driver = Path(playwright.__file__).resolve().parent / "driver"
    node = driver / ("node.exe" if os.name == "nt" else "node")
    print(f"playwright driver: {node} exists={node.is_file()}")
    if not node.is_file():
        raise SystemExit("Playwright's node driver is missing. Reinstall the playwright package.")
except SystemExit:
    raise
except Exception as exc:
    raise SystemExit(f"Playwright is not installed in this environment: {exc}") from exc

a = Analysis(
    ["desktop_web.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=["packaging/rthook_frozen.py"],
    excludes=["pkg_resources", "setuptools", "torch", "faster_whisper", "tensorflow", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TMI Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["brand/trend_mintt_icon.ico"],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TMI Studio",
)
