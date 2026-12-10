# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = []
hiddenimports += collect_submodules('finance_app')


a = Analysis(
    ['/Users/rishinkumar/Documents/Programming/Finance App /main.py'],
    pathex=[],
    binaries=[],
    datas=[('/Users/rishinkumar/Documents/Programming/Finance App /.venv/lib/python3.14/site-packages/nicegui', 'nicegui'), ('/Users/rishinkumar/Documents/Programming/Finance App /LICENSE', '.'), ('/Users/rishinkumar/Documents/Programming/Finance App /NOTICE', '.')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Finance Command Center',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['/Users/rishinkumar/Documents/Programming/Finance App /build/icon.png'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Finance Command Center',
)
app = BUNDLE(
    coll,
    name='Finance Command Center.app',
    icon='/Users/rishinkumar/Documents/Programming/Finance App /build/icon.png',
    bundle_identifier='app.financecommandcenter.desktop',
)
