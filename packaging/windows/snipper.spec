# PyInstaller spec for the Windows build: one folder, no console window.
# Build it with scripts/build_windows.ps1, which runs:
#   python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyinstaller packaging/windows/snipper.spec
import os
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

REPO = Path(SPECPATH).resolve().parents[1]  # noqa: F821 (SPECPATH is set by PyInstaller)
sys.path.insert(0, str(REPO))
sys.path.insert(0, SPECPATH)  # noqa: F821

from names import EXE_NAME, build_names  # noqa: E402
from snipper import APP_NAME, __version__  # noqa: E402
from snipper.plat.win import make_icon  # noqa: E402

names = build_names(__version__)
numbers = tuple(int(n) for n in names["AppNumVersion"].split("."))

# the app makes its icon in code (core.icon_image, from snipper/icon.png); write that same icon here
# for the exe and the installer
icon_dir = Path(workpath) / "icon"  # noqa: F821 (workpath is set by PyInstaller)
for old in icon_dir.glob("*.ico"):
    old.unlink()
icon = make_icon(icon_dir)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004,
                      fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Jack Neil"),
            StringStruct("FileDescription", APP_NAME),
            StringStruct("FileVersion", __version__),
            StringStruct("InternalName", APP_NAME),
            StringStruct("LegalCopyright", "Copyright (c) 2026 Jack Neil"),
            StringStruct("OriginalFilename", EXE_NAME),
            StringStruct("ProductName", APP_NAME),
            StringStruct("ProductVersion", __version__),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

# Copy as text uses Windows' text reader through PyWinRT. Each projected namespace is a
# module plus a _table.pywinrt data file beside it; winrt-runtime ships a PyInstaller hook
# (winrt/__pyinstaller) that collects every installed projection with its table. The three
# the app imports are named here too, and build_windows.ps1 checks every table made it in.
a = Analysis(  # noqa: F821
    [os.path.join(SPECPATH, "launch.py")],  # noqa: F821
    pathex=[str(REPO)],
    datas=[(str(REPO / "snipper" / "icon.png"), "snipper")],  # the icon's picture, beside core
    hiddenimports=["winrt.windows.graphics.imaging", "winrt.windows.media.ocr", "winrt.windows.storage.streams"],
    excludes=["pytest", "_pytest", "setuptools", "pip", "tkinter.test", "pydoc_data"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    icon=str(icon),
    version=version_info,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)  # noqa: F821
