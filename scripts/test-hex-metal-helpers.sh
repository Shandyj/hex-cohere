#!/bin/bash
# Run under the same single compute lock as the desktop tests.
set -euo pipefail
umask 077
ulimit -c 0
cd "$(dirname "$0")/.."
[[ "$(uname -sm)" == "Darwin arm64" ]] || exit 2
root="$(mktemp -d "${TMPDIR:-/tmp}/hex-helper.XXXXXXXX")"
root="$(cd "$root" && pwd -P)"
trap 'rm -rf "$root"' EXIT
mkdir -p "$root"/{home,tmp,cache}
export HOME="$root/home" CFFIXED_USER_HOME="$root/home" TMPDIR="$root/tmp" XDG_CACHE_HOME="$root/cache"
swift_flags=(-swift-version 5 -parse-as-library -sdk "$(xcrun --sdk macosx --show-sdk-path)" -target arm64-apple-macosx26.0)
xcrun swiftc "${swift_flags[@]}" -D HEX_LIBRARY_TESTS tools/hex_library/*.swift -lsqlite3 -o "$root/library"
"$root/library"
xcrun swiftc "${swift_flags[@]}" -D HEX_RUST_VIEW_TESTS tools/hex_rust_view/*.swift -lsqlite3 -o "$root/view"
"$root/view"
xcrun swiftc "${swift_flags[@]}" -D UPDATE_FIXTURES -module-name HexUpdateTests \
  -framework Foundation -framework Security -framework CryptoKit -lz \
  tools/hex_update/*.swift tools/hex_update/tests/*.swift -o "$root/update"
"$root/update"
python3 -E -s -B release/blood-publisher/test_publisher.py
python3 -E -s -B release/blood-publisher/test_on_device.py
python3 -E -s -B scripts/test-metal-cleanup.py
export PATH="/opt/homebrew/opt/openssl@3/bin:$PATH"
python3 -E -s -B release/blood-publisher/test_ed25519.py
"$root/update" --wire-fixture | python3 -E -s -B release/blood-publisher/test_wire.py
if command -v actionlint >/dev/null; then actionlint - < release/blood-publisher/blood-beta.yml.in; fi
