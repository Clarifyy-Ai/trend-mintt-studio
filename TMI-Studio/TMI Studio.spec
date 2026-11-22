# -*- mode: python ; coding: utf-8 -*-
# Build: .venv\Scripts\python.exe -m PyInstaller "TMI Studio.spec" --distpath dist-web --workpath build-web
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hiddenimports = []
for pkg in ('tmi', 'pipeline', 'uvicorn', 'webview', 'playwright', 'fastapi', 'starlette', 'multipart'):
    hiddenimports += collect_submodules(pkg)

datas = [('tmi/web/static', 'tmi/web/static')]
datas += collect_data_files('webview')
datas += collect_data_files('playwright')

a = Analysis(['desktop_web.py'], pathex=[], binaries=[], datas=datas, hiddenimports=hiddenimports,
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=['pkg_resources', 'setuptools'], noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='TMI Studio', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=True, console=False,
          disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
          codesign_identity=None, entitlements_file=None, icon=['brand/trend_mintt_icon.ico'])
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, upx_exclude=[], name='TMI Studio')
