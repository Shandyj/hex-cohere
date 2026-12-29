#!/bin/bash
# Opt-in macOS integration smoke. Requires the staged Swift runtime, two local
# packs, and HTTPS access for one pinned cleanup archive. Does not open the GUI.
set -euo pipefail
umask 077
ulimit -c 0
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$ROOT"
source "$ROOT/scripts/lib.sh"
if [[ "$(uname -sm)" != "Darwin arm64" || $# != 2 || "$1" != /*/cohere-metal-full-q8q4-head-q8 || "$2" != /*/cohere-metal-nano-q8q4 ]]; then
  echo "Usage on Apple Silicon: scripts/test-cleanup.sh /path/to/cohere-metal-full-q8q4-head-q8 /path/to/cohere-metal-nano-q8q4" >&2
  exit 2
fi
runtime="${METAL_SWIFT_STAGE:-$ROOT/.build/cohere}"
[[ -x "$BLOOD" && -d "$1" && -d "$2" && -s "$runtime/libHexCohereMetal.dylib" && -d "$runtime/CohereMetalKernels" ]] || {
  echo "Missing pack or staged runtime. Run scripts/build-cohere.sh first." >&2
  exit 1
}
tmp_root="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
out="$(mktemp -d "$tmp_root/hex-cleanup.XXXXXX")"
trap 'rm -rf -- "$out"' EXIT
export HOME="$out/home" CFFIXED_USER_HOME="$out/home" TMPDIR="$out/tmp"
export BLOOD_HEX_HOME="$HOME/profile" HEX_APPLICATION_SUPPORT_DIR="$HOME/other" HEX_CONFIG_DIR="$HOME/config"
export CLANG_MODULE_CACHE_PATH="$out/clang" XDG_CACHE_HOME="$out/cache" BLOOD_DB="$out/store"
export BLOOD_HEX_SILENT=1 BLOOD_TOOLCHAIN=local
unset BLOOD_HEX_MODEL BLOOD_HEX_SOCKET BLOOD_HEX_DSP_DYLIB HEX_AUDIO_FIXTURE HEX_COHERE_METAL_UNSUPPORTED HF_ENDPOINT
mkdir -p "$out/source" "$TMPDIR" "$BLOOD_HEX_HOME/models" "$HEX_APPLICATION_SUPPORT_DIR" "$HEX_CONFIG_DIR" "$CLANG_MODULE_CACHE_PATH" "$XDG_CACHE_HOME"

# Use a private workspace/store for the alternate entry point. No test command
# is built into the shipping app. Keep the production service providers intact.
cp -R cmd src libs pkg vendor tools resources shaders workspace.blood "$out/source/"
cp scripts/cleanup-smoke.blood.inc "$out/source/src/cleanup/smoke.blood"
cp -R "$runtime/libHexCohereMetal.dylib" "$runtime/CohereMetalKernels" "$out/"
cd "$out/source"
python3 -B - <<'PY'
from pathlib import Path

entry = Path("cmd/hex/main.blood")
source = entry.read_text()
call = "        hex.run_main()"
if source.count(call) != 1:
    raise SystemExit("Unexpected command entry point")
entry.write_text(source.replace(call, "        hex.run_cleanup_smoke()"))
PY
"$BLOOD" --db "$BLOOD_DB" --store-branch main load --stage-only "$PWD"
"$BLOOD" --db "$BLOOD_DB" --store-branch main build hex_cmd.main --release -o "$out/cleanup-smoke"

# File output only. No recording, playback, pasteboard, hotkeys, sockets or GUI.
cd "$out"
/usr/bin/say -o "$HOME/synthetic.aiff" "Send the report on Tuesday, no wait, Wednesday. We need fifty megabytes of cache."
/usr/bin/afconvert "$HOME/synthetic.aiff" "$HOME/synthetic.wav" -f WAVE -d LEI16@16000 -c 1
python3 -B - "$1" "$2" <<'PY'
import fcntl
import os
from pathlib import Path
import subprocess
import sys

models = Path(os.environ["BLOOD_HEX_HOME"]) / "models"
target = models / "cleanup-v3"
partial = models / "HexCleanupTagger-3-macos.zip.partial"

def run(phase, pack):
    env = dict(os.environ, CLEANUP_SMOKE_PHASE=phase, CLEANUP_SMOKE_PACK=pack)
    result = subprocess.run(["./cleanup-smoke"], env=env, timeout=360)
    if result.returncode:
        raise SystemExit(f"Cleanup smoke failed at {phase} (code {result.returncode})")

# Hold only the private installer lock until the cancel action has drained.
with (models / ".cleanup-v3.install.lock").open("xb") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    run("cancel", sys.argv[1])
if target.exists() or partial.exists():
    raise SystemExit("Cancel installed or partially downloaded a model")

# The first attempt must reject this complete-sized corrupt file without a
# network request. Only the Retry button can install the real archive.
with partial.open("xb") as bad:
    bad.truncate(30_444_561)
run("full", sys.argv[1])
pin = "7fe0c6d2d0330ad0ed7ceaf82c518cef4c04b12b28dfd12490a7dca9cdc1f603"
if (target / ".pin").read_text() != pin or partial.exists():
    raise SystemExit("Missing receipt or leftover download")
receipt = (target / ".pin").stat()
run("nano", sys.argv[2])
reopened = (target / ".pin").stat()
if (receipt.st_ino, receipt.st_mtime_ns) != (reopened.st_ino, reopened.st_mtime_ns):
    raise SystemExit("Restart replaced the verified installation")
if any(Path(os.environ["HEX_APPLICATION_SUPPORT_DIR"]).iterdir()):
    raise SystemExit("Unexpected write to the other application's model store")
print("Cleanup smoke passed with a disposable profile and two separate Metal processes")
PY
