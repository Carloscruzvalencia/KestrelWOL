# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller Spec (--onedir) para KestrelWOL
Compilación en directorio (--onedir) sin compresión UPX para minimizar
falsos positivos heurísticos (Trojan:Win32/Wacatac) en Windows Defender y SmartScreen.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

ROOT_DIR = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT_DIR / "assets" / "kestrelwol.ico"

added_datas = [
    (str(ROOT_DIR / "services/oui_db.zlib"), "services"),
    (str(ROOT_DIR / "assets"), "assets"),
    (str(ROOT_DIR / "docs"), "docs"),
    (str(ROOT_DIR / "LICENSE"), "."),
    (str(ROOT_DIR / "docs/PRIVACY.md"), "."),
    (str(ROOT_DIR / "README.md"), "."),
] + collect_data_files("customtkinter")

a = Analysis(
    [str(ROOT_DIR / "main.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=added_datas,
    hiddenimports=[
        "cli",
        "customtkinter",
        "pystray._win32",
        "PIL._tkinter_finder",
    ],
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
    name="KestrelWOL",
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
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="KestrelWOL",
)
