#!/bin/bash
# The signed, notarized release build, in the desktop session (the keychain is there):
#     open -a Terminal packaging/mac/release.command
# Everything goes to build/mac/release.log too; the last line says BUILD_DONE and the exit code.
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="$HERE/../../build/mac/release.log"
mkdir -p "$(dirname "$LOG")"
bash "$HERE/build_mac.sh" --sign 2>&1 | tee "$LOG"
echo "BUILD_DONE rc=${PIPESTATUS[0]}" | tee -a "$LOG"
echo "You can close this window."
