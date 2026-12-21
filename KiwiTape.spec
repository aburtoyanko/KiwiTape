# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec para compilar KiwiTape.exe (modo --onedir portable)."""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

datas = [
    ("static", "static"),
    *collect_data_files("ytmusicapi"),
    *collect_data_files("yt_dlp_ejs"),
    *collect_data_files("certifi"),
]

hiddenimports = [
    *collect_submodules("uvicorn"),
    *collect_submodules("fastapi"),
    *collect_submodules("starlette"),
    *collect_submodules("pydantic"),
    *collect_submodules("mutagen"),
    *collect_submodules("ytmusicapi"),
    "yt_dlp",
    *collect_submodules("yt_dlp_ejs"),
    "PIL",
    "PIL._imaging",
    "rapidfuzz",
    "tkinter",
    "tkinter.filedialog",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "numpy", "pandas", "matplotlib", "scipy"],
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
    exclude_binaries=True,
    name="KiwiTape",
    icon="static/icons/kiwitape.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="KiwiTape",
)
