#!/bin/bash
# Build Jacked Magic Snipper for macOS, into dist/mac/.
#
#   packaging/mac/build_mac.sh
#       A dev build: "Jacked Magic Snipper Dev.app" with the bundle id com.jackmd.jackedmagicsnipper.dev,
#       signed ad hoc, and JackedMagicSnipper-mac-dev.dmg. It never carries the release's bundle id:
#       macOS ties permissions to the bundle id, and an ad hoc build of the release id can pin them
#       to itself.
#
#   packaging/mac/build_mac.sh --sign
#       The release: "Jacked Magic Snipper.app", com.jackmd.jackedmagicsnipper, signed with the
#       Developer ID under the hardened runtime, every piece of code in it checked for the team id,
#       notarized (xcrun notarytool, keychain profile snipper-notary) and stapled, then
#       JackedMagicSnipper-mac.dmg with the app and an Applications link, signed, notarized and
#       stapled the same way, then checked with spctl and stapler validate. Any of that failing
#       stops the build. The release id is only ever built here, and is signed before anything can
#       open it.
#       --no-notarize   sign only, for a local test of the signed app; its disk image is called
#                       JackedMagicSnipper-mac-unnotarized.dmg so it's never mistaken for a release
#       --no-dmg        stop after the app
#       --fallback-entitlements
#                       sign with entitlements-fallback.plist instead (only if a signed build breaks);
#                       only with --no-notarize
#
# Signing needs the login keychain, which an ssh session can't reach: run it in the desktop
# session, through release.command or signed-test.command (open -a Terminal <file>).
#
# The build runs in its own venv (build/mac/venv) with exactly the packages in
# packaging/mac/requirements-lock.txt, every file checked against its hash.
#   SNIPPER_PYTHON         the Python 3.13 (python.org, with Tk) to make that venv from; by default
#                          ~/.venvs/snipper's, then the repo's .venv's, then python3
#   SNIPPER_LOCK           another hash-locked requirements file
#   SNIPPER_SIGN_IDENTITY  the signing identity; by default the first "Developer ID Application" one
#   SNIPPER_TEAM_ID        the team every signature must carry (default H8935EWUM5)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SIGN=0 NOTARIZE=1 DMG=1 ENT="$HERE/entitlements.plist" FALLBACK=0
for arg in "$@"; do
  case "$arg" in
    --sign) SIGN=1 ;;
    --no-notarize) NOTARIZE=0 ;;
    --no-dmg) DMG=0 ;;
    --fallback-entitlements) ENT="$HERE/entitlements-fallback.plist"; FALLBACK=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
[ "$SIGN" = 1 ] || NOTARIZE=0  # a dev build is never notarized
TEAM_ID="${SNIPPER_TEAM_ID:-H8935EWUM5}"
PROFILE="snipper-notary"
LOCK="${SNIPPER_LOCK:-$HERE/requirements-lock.txt}"

fail() { echo "BUILD FAILED: $*" >&2; exit 1; }

if [ "$FALLBACK" = 1 ] && [ "$NOTARIZE" = 1 ]; then
  fail "--fallback-entitlements loosens the hardened runtime, so it's for a local test only: add --no-notarize."
fi

if [ "$SIGN" = 1 ]; then
  NAME="Jacked Magic Snipper"; BUNDLE_ID="com.jackmd.jackedmagicsnipper"
  if [ "$NOTARIZE" = 1 ]; then DMG_NAME="JackedMagicSnipper-mac.dmg"; else DMG_NAME="JackedMagicSnipper-mac-unnotarized.dmg"; fi
  IDENTITY="${SNIPPER_SIGN_IDENTITY:-}"
  if [ -z "$IDENTITY" ]; then
    IDENTITY="$(security find-identity -v -p codesigning | awk -F'"' '/Developer ID Application/ {print $2; exit}')"
  fi
  [ -n "$IDENTITY" ] || fail "no Developer ID Application identity in the keychain (or it's locked: run this in the desktop session)."
  if [ "$NOTARIZE" = 1 ] && ! xcrun notarytool history --keychain-profile "$PROFILE" > /dev/null 2>&1; then
    echo "notarytool can't use the keychain profile $PROFILE: it isn't there, or there's no network." >&2
    echo "Make it once, in Terminal (it asks for an app-specific password from appleid.apple.com):" >&2
    echo "    xcrun notarytool store-credentials $PROFILE --apple-id <your Apple ID> --team-id $TEAM_ID" >&2
    fail "or build with --no-notarize for a local test (never a release)."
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

echo "== build venv, from $LOCK"
[ -f "$LOCK" ] || fail "no hash-locked requirements at $LOCK."
BASE="${SNIPPER_PYTHON:-}"
if [ -z "$BASE" ]; then
  for candidate in "$HOME/.venvs/snipper/bin/python" "$ROOT/.venv/bin/python"; do
    if [ -x "$candidate" ]; then BASE="$candidate"; break; fi
  done
fi
BASE="${BASE:-python3}"
command -v "$BASE" > /dev/null || fail "no Python at $BASE to make the build venv from (set SNIPPER_PYTHON)."
if [ -z "${SNIPPER_LOCK:-}" ]; then
  "$BASE" "$HERE/lock_check.py" || fail "the lock doesn't match requirements.txt and build-requirements.txt."
fi
VENV="$WORK/venv"
PY="$VENV/bin/python"
WANT="$(shasum -a 256 "$LOCK" | cut -d' ' -f1) $("$BASE" -c 'import sys; print(sys.version.split()[0])')"
if [ ! -x "$PY" ] || [ "$(cat "$VENV/.locked" 2>/dev/null)" != "$WANT" ]; then
  "$BASE" -m venv --clear "$VENV"
  "$PY" -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps -r "$LOCK" \
    || fail "the locked packages didn't install (a hash that doesn't match fails here too)."
  echo "$WANT" > "$VENV/.locked"
fi
"$PY" -c 'import tkinter, PyInstaller, objc, quickmachotkey; print("Python", __import__("sys").version.split()[0], "Tk", tkinter.TkVersion, "PyInstaller", PyInstaller.__version__)'

echo "== $NAME ($BUNDLE_ID)"
"$PY" "$HERE/make_icns.py" "$WORK/JackedMagicSnipper.icns"

echo "== PyInstaller"
SNIPPER_ROOT="$ROOT" SNIPPER_BUNDLE_ID="$BUNDLE_ID" SNIPPER_APP_NAME="$NAME" SNIPPER_ICNS="$WORK/JackedMagicSnipper.icns" \
  "$PY" -m PyInstaller --noconfirm --clean --distpath "$STAGE" --workpath "$WORK/pyinstaller" "$HERE/snipper.spec" \
  > "$WORK/pyinstaller.log" 2>&1 || { tail -n 40 "$WORK/pyinstaller.log"; fail "PyInstaller failed."; }
tail -n 8 "$WORK/pyinstaller.log"
BUILT="$STAGE/$NAME.app"

check_team() {  # check_team <app>: every Mach-O file in it must be signed by our team
  local count=0 bad=0 file team
  while IFS= read -r -d '' file; do
    case "$(file -b "$file")" in Mach-O*) ;; *) continue ;; esac
    count=$((count + 1))
    team="$(codesign -dv "$file" 2>&1 | sed -n 's/^TeamIdentifier=//p' || true)"  # unsigned: codesign fails
    if [ "$team" != "$TEAM_ID" ]; then
      echo "  not signed by team $TEAM_ID (TeamIdentifier=${team:-none}): ${file#"$1"/}" >&2
      bad=$((bad + 1))
    fi
  done < <(find "$1" -type f -print0)
  [ "$count" -gt 0 ] || fail "found no code in $1 to check."
  [ "$bad" = 0 ] || fail "$bad of $count pieces of code in the app aren't signed with the Developer ID of team $TEAM_ID."
  echo "all $count Mach-O files carry TeamIdentifier=$TEAM_ID"
}

notarize() {  # notarize <file to submit> <file to staple>
  if [ "$NOTARIZE" = 0 ]; then echo "notarizing skipped (--no-notarize)"; return 0; fi
  local result="$WORK/notary-$(basename "$1").json" status id
  xcrun notarytool submit "$1" --keychain-profile "$PROFILE" --wait --output-format json > "$result" \
    || { cat "$result" >&2; fail "notarytool couldn't submit $(basename "$1")."; }
  status="$("$PY" -c 'import json, sys; print(json.load(open(sys.argv[1])).get("status", ""))' "$result" || true)"
  id="$("$PY" -c 'import json, sys; print(json.load(open(sys.argv[1])).get("id", ""))' "$result" || true)"
  if [ "$status" != "Accepted" ]; then
    cat "$result" >&2
    echo "Apple's log of it: xcrun notarytool log $id --keychain-profile $PROFILE" >&2
    fail "notarizing $(basename "$1") ended as ${status:-unknown}, not Accepted."
  fi
  echo "notarized $(basename "$1") (submission $id)"
  xcrun stapler staple "$2" || fail "stapler couldn't staple the ticket to $(basename "$2")."
}

if [ "$SIGN" = 1 ]; then
  echo "== codesign the app"
  codesign --force --deep --options runtime --timestamp --entitlements "$ENT" -s "$IDENTITY" "$BUILT"
  codesign --verify --deep --strict --verbose=2 "$BUILT"
  check_team "$BUILT"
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
    < /dev/null > "$WORK/hdiutil.log" 2>&1 || { cat "$WORK/hdiutil.log"; fail "hdiutil couldn't make the disk image."; }
  if [ "$SIGN" = 1 ]; then
    codesign --force --timestamp -s "$IDENTITY" "$OUT/$DMG_NAME"
    notarize "$OUT/$DMG_NAME" "$OUT/$DMG_NAME"
  fi
fi

echo "== check"
codesign -dv "$APP" 2>&1 | grep -E "^(Identifier|Format|Signature|Authority|TeamIdentifier|Runtime)" || true
/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" -c "Print :CFBundleShortVersionString" -c "Print :LSUIElement" \
  -c "Print :LSMinimumSystemVersion" "$APP/Contents/Info.plist"
if [ "$NOTARIZE" = 1 ]; then
  spctl -a -vv "$APP" || fail "Gatekeeper (spctl) rejects the app."
  xcrun stapler validate "$APP" || fail "the app has no valid stapled ticket."
  if [ "$DMG" = 1 ]; then
    spctl -a -vv -t open --context context:primary-signature "$OUT/$DMG_NAME" || fail "Gatekeeper (spctl) rejects the disk image."
    xcrun stapler validate "$OUT/$DMG_NAME" || fail "the disk image has no valid stapled ticket."
  fi
elif [ "$SIGN" = 1 ]; then
  echo "Gatekeeper's view, for information (an app that isn't notarized is rejected):"
  spctl -a -vv "$APP" || true
fi
du -sh "$APP"
if [ "$DMG" = 1 ]; then ls -l "$OUT/$DMG_NAME"; shasum -a 256 "$OUT/$DMG_NAME"; fi
echo "BUILD_OK $APP"
