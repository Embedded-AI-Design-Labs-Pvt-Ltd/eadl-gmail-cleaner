# -*- mode: python ; coding: utf-8 -*-
# Windows/macOS/Linux PyInstaller spec. Build on the target operating system.

from pathlib import Path

root = Path(SPECPATH).resolve().parent
resources = root / "src" / "eadl_gmail_cleaner" / "resources"
icon = root / "assets" / "eadl.ico"

a = Analysis(
    [str(root / "src" / "eadl_gmail_cleaner" / "__main__.py")],
    pathex=[str(root / "src")],
    binaries=[],
    datas=[
        (str(resources), "resources"),
        (str(resources), "eadl_gmail_cleaner/resources"),
    ],
    hiddenimports=[
        "keyring.backends.Windows",
        "keyring.backends.macOS",
        "keyring.backends.SecretService",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "tkinter",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EADL Gmail Cleaner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EADL Gmail Cleaner",
)
