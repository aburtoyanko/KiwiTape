# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec para compilar KiwiTape.exe (modo --onedir portable)."""

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

block_cipher = None

wv_datas, wv_bins, wv_hidden = collect_all("webview")
pn_datas, pn_bins, pn_hidden = collect_all("pythonnet")
cl_datas, cl_bins, cl_hidden = collect_all("clr_loader")
cr_datas, cr_bins, cr_hidden = collect_all("cryptography")

datas = [
    ("static", "static"),
    *collect_data_files("ytmusicapi"),
    *collect_data_files("yt_dlp_ejs"),
    *collect_data_files("certifi"),
    *wv_datas,
    *pn_datas,
    *cl_datas,
    *cr_datas,
]

binaries = [
    *wv_bins,
    *pn_bins,
    *cl_bins,
    *cr_bins,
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
    "segno",
    "tkinter",
    "tkinter.filedialog",
    *wv_hidden,
    *pn_hidden,
    *cl_hidden,
    *cr_hidden,
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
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
    version="version_info.txt",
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
