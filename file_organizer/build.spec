# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：在仓库根目录执行
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyinstaller file_organizer/build.spec
"""

from pathlib import Path

spec_dir = Path(SPECPATH)  # noqa: F821 - PyInstaller 注入
project_root = spec_dir.parent

a = Analysis(
    [str(spec_dir / "main.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="FileOrganizer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(spec_dir / "version_info.txt"),
)
