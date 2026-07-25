# -*- mode: python ; coding: utf-8 -*-
import sys

block_cipher = None
icon_file = "icon.ico" if sys.platform.startswith("win") else "icon.icns"


a = Analysis(
    ["exporter.py"],
    pathex=[],
    binaries=[],
    datas=[("dz_logo.png", "."), ("exiftool", "exiftool")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    name="exporter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file,
    exclude_binaries=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="exporter",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Embedded JPEG Exporter.app",
        icon="icon.icns",
        bundle_identifier="com.dz.exporter",
    )
