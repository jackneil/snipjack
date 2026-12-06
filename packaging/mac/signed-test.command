#!/bin/bash
# A Developer ID signed build of the release app for testing on this Mac: signed, not notarized,
# no DMG. It has the release's bundle id and team, so it gets the permissions granted to the app.
#     open -a Terminal packaging/mac/signed-test.command
# Everything goes to build/mac/signed-test.log too; the last line says BUILD_DONE and the exit code.
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="$HERE/../../build/mac/signed-test.log"
mkdir -p "$(dirname "$LOG")"
bash "$HERE/build_mac.sh" --sign --no-notarize --no-dmg 2>&1 | tee "$LOG"
echo "BUILD_DONE rc=${PIPESTATUS[0]}" | tee -a "$LOG"
echo "You can close this window."
