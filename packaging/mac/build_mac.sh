#!/bin/bash
# Build Jacked Magic Snipper for macOS, into dist/mac/.
#
#   packaging/mac/build_mac.sh
#       A dev build: "Jacked Magic Snipper Dev.app" with the bundle id com.jackmd.jackedmagicsnipper.dev,
#       signed ad hoc, and its DMG. It never carries the release's bundle id: macOS ties permissions
#       to the bundle id, and an ad hoc build of the release id can pin them to itself.
#
#   packaging/mac/build_mac.sh --sign
#       The release: "Jacked Magic Snipper.app", com.jackmd.jackedmagicsnipper, signed with the
#       Developer ID under the hardened runtime, notarized (xcrun notarytool, keychain profile
#       snipper-notary) and stapled when that profile exists, then JackedMagicSnipper-mac.dmg with the
#       app and an Applications link, signed, notarized and stapled the same way, then checked with
#       spctl and stapler validate. The release id is only ever built here, and is signed before
#       anything can open it.
#       --no-notarize   sign only (for a local test of the signed app)
#       --no-dmg        stop after the app
#       --fallback-entitlements
#                       sign with entitlements-fallback.plist instead (only if a signed build breaks)
#
# Signing needs the login keychain, which an ssh session can't reach: run it in the desktop
# session, through release.command or signed-test.command (open -a Terminal <file>).
# SNIPPER_SIGN_IDENTITY names the identity; by default the first "Developer ID Application" one.
# SNIPPER_PYTHON names the Python that has the app's requirements and PyInstaller; by default the
# repo's .venv, then ~/.venvs/snipper, then python3.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SIGN=0 NOTARIZE=1 DMG=1 ENT="$HERE/entitlements.plist"
for arg in "$@"; do
  case "$arg" in
    --sign) SIGN=1 ;;
    --no-notarize) NOTARIZE=0 ;;
    --no-dmg) DMG=0 ;;
    --fallback-entitlements) ENT="$HERE/entitlements-fallback.plist" ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

PY="${SNIPPER_PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in "$ROOT/.venv/bin/python" "$HOME/.venvs/snipper/bin/python"; do
    if [ -x "$candidate" ]; then PY="$candidate"; break; fi
  done
fi
PY="${PY:-python3}"

if [ "$SIGN" = 1 ]; then
  NAME="Jacked Magic Snipper"; BUNDLE_ID="com.jackmd.jackedmagicsnipper"; DMG_NAME="JackedMagicSnipper-mac.dmg"
  IDENTITY="${SNIPPER_SIGN_IDENTITY:-}"
  if [ -z "$IDENTITY" ]; then
    IDENTITY="$(security find-identity -v -p codesigning | awk -F'"' '/Developer ID Application/ {print $2; exit}')"
  fi
  if [ -z "$IDENTITY" ]; then
    echo "No Developer ID Application identity in the keychain (or it is locked: run this in the desktop session)." >&2
    exit 3
  fi
else
  NAME="Jacked Magic Snipper Dev"; BUNDLE_ID="com.jackmd.jackedmagicsnipper.dev"; DMG_NAME="JackedMagicSnipper-mac-dev.dmg"
fi

OUT="$ROOT/dist/mac"
WORK="$ROOT/build/mac"
STAGE="$WORK/stage"
APP="$OUT/$NAME.app"
mkdir -p "$OUT" "$WORK"
rm -rf "$STAGE" "$APP" "$OUT/$DMG_NAME"

echo "== $NAME ($BUNDLE_ID), Python: $PY"
"$PY" "$HERE/make_icns.py" "$WORK/JackedMagicSnipper.icns"

echo "== PyInstaller"
SNIPPER_ROOT="$ROOT" SNIPPER_BUNDLE_ID="$BUNDLE_ID" SNIPPER_APP_NAME="$NAME" SNIPPER_ICNS="$WORK/JackedMagicSnipper.icns" \
  "$PY" -m PyInstaller --noconfirm --clean --distpath "$STAGE" --workpath "$WORK/pyinstaller" "$HERE/snipper.spec" \
  > "$WORK/pyinstaller.log" 2>&1 || { tail -n 40 "$WORK/pyinstaller.log"; exit 1; }
tail -n 8 "$WORK/pyinstaller.log"
BUILT="$STAGE/$NAME.app"

notarize() {  # notarize() <file to submit> <file to staple>
  if [ "$NOTARIZE" = 0 ]; then echo "notarizing skipped (--no-notarize)"; return 0; fi
  if ! xcrun notarytool history --keychain-profile snipper-notary > /dev/null 2>&1; then
    echo "notarizing skipped: no notarytool keychain profile called snipper-notary"; return 0
  fi
  xcrun notarytool submit "$1" --keychain-profile snipper-notary --wait
  xcrun stapler staple "$2"
}

if [ "$SIGN" = 1 ]; then
  echo "== codesign the app"
  codesign --force --deep --options runtime --timestamp --entitlements "$ENT" -s "$IDENTITY" "$BUILT"
  codesign --verify --deep --strict --verbose=2 "$BUILT"
  echo "== notarize the app"
  ditto -c -k --keepParent "$BUILT" "$WORK/app.zip"
  notarize "$WORK/app.zip" "$BUILT"
fi
ditto "$BUILT" "$APP"

if [ "$DMG" = 1 ]; then
  echo "== DMG"
  rm -rf "$WORK/dmg"
  mkdir -p "$WORK/dmg"
  ditto "$APP" "$WORK/dmg/$NAME.app"
  ln -s /Applications "$WORK/dmg/Applications"
  # its helper outlives it and would hold a caller's pipe open: give it a file, not our output
  hdiutil create -volname "$NAME" -srcfolder "$WORK/dmg" -ov -format UDZO "$OUT/$DMG_NAME" \
    < /dev/null > "$WORK/hdiutil.log" 2>&1 || { cat "$WORK/hdiutil.log"; exit 1; }
  if [ "$SIGN" = 1 ]; then
    codesign --force --timestamp -s "$IDENTITY" "$OUT/$DMG_NAME"
    notarize "$OUT/$DMG_NAME" "$OUT/$DMG_NAME"
  fi
fi

echo "== check"
codesign -dv "$APP" 2>&1 | grep -E "^(Identifier|Format|Signature|Authority|TeamIdentifier|Runtime)" || true
/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" -c "Print :CFBundleShortVersionString" -c "Print :LSUIElement" \
  -c "Print :LSMinimumSystemVersion" "$APP/Contents/Info.plist"
if [ "$SIGN" = 1 ]; then
  spctl -a -vv "$APP" || true
  xcrun stapler validate "$APP" || true
  if [ "$DMG" = 1 ]; then
    spctl -a -vv -t open --context context:primary-signature "$OUT/$DMG_NAME" || true
    xcrun stapler validate "$OUT/$DMG_NAME" || true
  fi
fi
du -sh "$APP"
if [ "$DMG" = 1 ]; then ls -l "$OUT/$DMG_NAME"; shasum -a 256 "$OUT/$DMG_NAME"; fi
echo "BUILD_OK $APP"
