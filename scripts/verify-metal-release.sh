#!/bin/bash
# Read-only distribution and network check. Never launches the GUI or swaps bundles.
set -euo pipefail
umask 077
ulimit -c 0
cd "$(dirname "$0")/.."
[[ $# == 2 && "$1" == /* && ( "$2" == /* || "$2" == --github ) ]] || exit 2
work="$(mktemp -d "$TMPDIR/metal-readback.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
export TMPDIR="$work"
xcrun swiftc -swift-version 5 -parse-as-library -target arm64-apple-macosx26.0 \
  -D UPDATE_READBACK -framework Foundation -framework CryptoKit -framework Security -lz \
  tools/hex_update/*.swift tools/hex_update/tests/Readback.swift -o "$work/release-check"
"$work/release-check" "$1" "$2"
