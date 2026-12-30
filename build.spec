# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for MediaDock (Windows).

Build command:
    .venv\\Scripts\\pyinstaller.exe build.spec --noconfirm
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()

binaries = []
for tool_name in ("ffmpeg.exe", "ffprobe.exe", "deno.exe"):
    tool_path = ROOT / "tool" / tool_name
    if tool_path.is_file():
        binaries.append((str(tool_path), "tool"))

datas = [
    (str(ROOT / "src" / "ui" / "styles" / "*.qss"), "styles"),
]

resources_dir = ROOT / "src" / "resources"
if resources_dir.is_dir():
    for asset in resources_dir.iterdir():
        if asset.is_file():
            datas.append((str(asset), "resources"))

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "mutagen.id3",
        "PyQt6.QtSvg",
        "yt_dlp",
        "yt_dlp_ejs",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

icon_path = ROOT / "src" / "resources" / "app_icon.ico"
version_path = ROOT / "version_info.txt"

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MediaDock",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_path) if icon_path.is_file() else None,
    version=str(version_path) if version_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="MediaDock",
)
