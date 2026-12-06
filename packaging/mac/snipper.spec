# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Mac app (onedir .app). build_mac.sh runs it with SNIPPER_ROOT (the repo),
# SNIPPER_BUNDLE_ID, SNIPPER_APP_NAME and SNIPPER_ICNS set: a dev build gets its own bundle id, so
# it never meets the permissions macOS keeps for the signed release's id.
import os
import re
import sys

ROOT = os.environ["SNIPPER_ROOT"]
sys.path.insert(0, ROOT)
import snipper  # noqa: E402

VERSION = snipper.__version__
SHORT = re.match(r"\d+(?:\.\d+){0,2}", VERSION).group(0)  # macOS wants plain numbers: 1.0.0.dev0 -> 1.0.0
NAME = os.environ.get("SNIPPER_APP_NAME", snipper.APP_NAME)
BUNDLE_ID = os.environ.get("SNIPPER_BUNDLE_ID", snipper.BUNDLE_ID)

a = Analysis(
    [os.path.join(SPECPATH, "launch.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, "snipper", "icon.png"), "snipper")],  # the icon's picture, beside core
    hiddenimports=["snipper.plat.mac", "snipper.app", "snipper.selftest", "tkinter", "objc", "AppKit",
                   "Foundation", "Quartz", "Vision", "ApplicationServices", "quickmachotkey",
                   "quickmachotkey._MinimalHIToolbox"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["winrt"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    strip=False,
    upx=False,
    console=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,  # build_mac.sh signs; PyInstaller only signs ad hoc
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=NAME)
app = BUNDLE(
    coll,
    name=f"{NAME}.app",
    icon=os.environ.get("SNIPPER_ICNS") or None,
    bundle_identifier=BUNDLE_ID,
    version=SHORT,
    info_plist={
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleShortVersionString": SHORT,
        "CFBundleVersion": SHORT,
        "LSUIElement": True,  # a menu bar app: no Dock icon
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Copyright (c) 2026 Jack Neil",
    },
)
