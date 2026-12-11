#!/usr/bin/env bash
# End-to-end acceptance harness for the Hex cohere-metal fork on macOS.
#
# Runs a release "Hex Test.app" copied outside the build tree against a WAV
# fixture (HEX_AUDIO_FIXTURE) and isolated HEX_APPLICATION_SUPPORT_DIR so the
# user's real Hex install and data are never touched.
#
# Usage:
#   native/cohere_metal/acceptance.sh \
#     --fixture /path/to/short.wav \
#     [--local-bundle "$HOME/.cache/cohere-metal/nano-q8q4"] \
#     [--target-dir /path/to/cargo-target] \
#     [--upstream-ref 92d8bb442] \
#     [--toolchain 1.100.1] \
#     [--runs 10] \
#     [--idle-secs 20] \
#     [--silence-ms 2000] \
#     [--stop-after-ms 500] \
#     [--seed-models DIR]       # clone already-downloaded models into the app's data
#     [--compare "label|model_id|key=value,key=value"]...  # extra series on the same app
#     [--compare-only]          # skip the keep-warm test, upstream, and unsupported steps
#     [--expected-text "Expected transcript..."] \
#     [--reuse-app /path/to/Hex\ Test.app] \
#     [--with-keep-warm-test]

set -Eeuo pipefail

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd)

FIXTURE="${HEX_ACCEPTANCE_FIXTURE:-}"
LOCAL_BUNDLE="${HEX_COHERE_METAL_LOCAL_BUNDLE:-${HOME}/.cache/cohere-metal/nano-q8q4}"
TARGET_DIR="${CARGO_TARGET_DIR:-$ROOT/target}"
UPSTREAM_REF="92d8bb442"
TOOLCHAIN="${RUSTUP_TOOLCHAIN:-1.100.1}"
RUNS=10
IDLE_SECS=20
SILENCE_MS=2000
STOP_AFTER_MS=500
SEED_MODELS=""
COMPARES=()
COMPARE_ONLY=0
EXPECTED_TEXT=""
REUSE_APP=""
RUN_KEEP_WARM_TEST=0

usage() {
  sed -n '2,20p' "$0" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --fixture) FIXTURE="${2:?missing value for --fixture}"; shift 2 ;;
    --local-bundle) LOCAL_BUNDLE="${2:?missing value for --local-bundle}"; shift 2 ;;
    --target-dir) TARGET_DIR="${2:?missing value for --target-dir}"; shift 2 ;;
    --upstream-ref) UPSTREAM_REF="${2:?missing value for --upstream-ref}"; shift 2 ;;
    --toolchain) TOOLCHAIN="${2:?missing value for --toolchain}"; shift 2 ;;
    --runs) RUNS="${2:?missing value for --runs}"; shift 2 ;;
    --idle-secs) IDLE_SECS="${2:?missing value for --idle-secs}"; shift 2 ;;
    --silence-ms) SILENCE_MS="${2:?missing value for --silence-ms}"; shift 2 ;;
    --stop-after-ms) STOP_AFTER_MS="${2:?missing value for --stop-after-ms}"; shift 2 ;;
    --seed-models) SEED_MODELS="${2:?missing value for --seed-models}"; shift 2 ;;
    --compare) COMPARES+=("${2:?missing value for --compare}"); shift 2 ;;
    --compare-only) COMPARE_ONLY=1; shift ;;
    --expected-text) EXPECTED_TEXT="${2:?missing value for --expected-text}"; shift 2 ;;
    --reuse-app) REUSE_APP="${2:?missing value for --reuse-app}"; shift 2 ;;
    --with-keep-warm-test) RUN_KEEP_WARM_TEST=1; shift ;;
    -h|--help) usage ;;
    *) echo "Unknown argument: $1" >&2; usage ;;
  esac
done

if [ -z "$FIXTURE" ] || [ ! -f "$FIXTURE" ]; then
  echo "ERROR: --fixture must point to an existing WAV file (got: '${FIXTURE}')" >&2
  exit 2
fi
if [ ! -d "$LOCAL_BUNDLE" ]; then
  echo "ERROR: --local-bundle directory not found: $LOCAL_BUNDLE" >&2
  exit 2
fi

WORK_DIR=$(mktemp -d "${TMPDIR%/}/hex-cohere-acceptance.XXXXXX")
UPSTREAM_WT=""
ACTIVE_PID=""
ACTIVE_BIN=""
ACTIVE_SUPPORT=""
ACTIVE_HF=""
ACTIVE_FIXTURE=""
ACTIVE_BUNDLE=""
ACTIVE_UNSUPPORTED="0"

unset_hex_env() {
  local v
  for v in $(compgen -e); do
    case "$v" in
      HEX_*|WGPU_*|RUNE_*|RUST_LOG|HF_HOME|HF_ENDPOINT)
        unset "$v"
        ;;
    esac
  done
}

run_clean_env() {
  local support_dir="$1"
  local hf_cache="$2"
  local fixture_wav="$3"
  local local_bundle="$4"
  local unsupported="$5"
  shift 5
  (
    unset_hex_env
    export HEX_APPLICATION_SUPPORT_DIR="$support_dir"
    export HEX_DISABLE_UPDATES=1
    export HF_HUB_CACHE="$hf_cache"
    export HEX_AUDIO_FIXTURE="$fixture_wav"
    if [ -n "$local_bundle" ]; then
      export HEX_COHERE_METAL_LOCAL_BUNDLE="$local_bundle"
    fi
    if [ "$unsupported" = "1" ]; then
      export HEX_COHERE_METAL_UNSUPPORTED=1
    fi
    exec "$@"
  )
}

quit_active_app() {
  if [ -z "${ACTIVE_PID:-}" ]; then
    return 0
  fi
  local pid="$ACTIVE_PID"
  local bin="$ACTIVE_BIN"
  local support="$ACTIVE_SUPPORT"
  local hf="$ACTIVE_HF"
  local fixture="$ACTIVE_FIXTURE"
  local bundle="$ACTIVE_BUNDLE"
  local unsupported="$ACTIVE_UNSUPPORTED"
  ACTIVE_PID=""

  if kill -0 "$pid" 2>/dev/null; then
    run_clean_env "$support" "$hf" "$fixture" "$bundle" "$unsupported" "$bin" quit --json >/dev/null 2>&1 || \
      run_clean_env "$support" "$hf" "$fixture" "$bundle" "$unsupported" "$bin" quit --force --json >/dev/null 2>&1 || true
    local i=0
    while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 100 ]; do
      sleep 0.1
      i=$((i + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      echo "WARN: hex quit did not stop pid $pid within 10s; sending SIGTERM" >&2
      kill -TERM "$pid" 2>/dev/null || true
      i=0
      while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 50 ]; do
        sleep 0.1
        i=$((i + 1))
      done
    fi
    if kill -0 "$pid" 2>/dev/null; then
      echo "WARN: pid $pid still alive after SIGTERM; sending SIGKILL" >&2
      kill -KILL "$pid" 2>/dev/null || true
    fi
  fi
  wait "$pid" 2>/dev/null || true
}

cleanup() {
  local rc=$?
  quit_active_app
  if [ -n "$UPSTREAM_WT" ] && [ -d "$UPSTREAM_WT" ]; then
    git -C "$ROOT" worktree remove --force "$UPSTREAM_WT" >/dev/null 2>&1 || true
  fi
  exit "$rc"
}
on_err() {
  local rc=$?
  local line="${BASH_LINENO[0]:-?}"
  echo "ERROR: acceptance.sh failed at line ${line} (exit ${rc}): ${BASH_COMMAND}" >&2
}
trap on_err ERR
trap cleanup EXIT INT TERM

snapshot_isolation() {
  local out="$1"
  {
    echo "=== stat ==="
    for root_dir in "$HOME/Library/Application Support/hex" "$HOME/.config/hex"; do
      if [ -e "$root_dir" ]; then
        find "$root_dir" -print0 | xargs -0 stat -f "%m %z %N" | LC_ALL=C sort
      else
        echo "ABSENT $root_dir"
      fi
    done
    for f in "/Applications/Hex.app/Contents/Info.plist" "/Applications/Hex.app/Contents/MacOS/hex"; do
      if [ -e "$f" ]; then
        stat -f "%m %z %N" "$f"
      else
        echo "ABSENT $f"
      fi
    done
    echo "=== readlink ~/.local/bin/hex ==="
    if [ -L "$HOME/.local/bin/hex" ]; then
      readlink "$HOME/.local/bin/hex"
    elif [ -e "$HOME/.local/bin/hex" ]; then
      echo "NOT_A_SYMLINK"
    else
      echo "ABSENT"
    fi
    echo "=== hex-test paths ==="
    for p in "$HOME/Library/Application Support/hex-test" "$HOME/.config/hex-test"; do
      if [ -e "$p" ]; then
        echo "EXISTS $p"
      else
        echo "ABSENT $p"
      fi
    done
    echo "=== LaunchAgents ==="
    if [ -d "$HOME/Library/LaunchAgents" ]; then
      ls -1A "$HOME/Library/LaunchAgents" | LC_ALL=C sort
    else
      echo "ABSENT $HOME/Library/LaunchAgents"
    fi
  } > "$out"
}

prepare_padded_wav() {
  local src="$1"
  local dst="$2"
  local silence_ms="$3"
  python3 - "$src" "$dst" "$silence_ms" <<'PY'
import struct, sys

src, dst, silence_ms = sys.argv[1], sys.argv[2], int(sys.argv[3])
raw = open(src, "rb").read()
if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
    raise SystemExit(f"not a RIFF/WAVE file: {src}")

fmt_payload = None
data_payload = None
at = 12
while at + 8 <= len(raw):
    cid = raw[at:at + 4]
    csz = struct.unpack("<I", raw[at + 4:at + 8])[0]
    body = raw[at + 8:at + 8 + csz]
    if cid == b"fmt ":
        fmt_payload = body
    elif cid == b"data":
        data_payload = body
    at += 8 + csz + (csz & 1)

if fmt_payload is None or data_payload is None:
    raise SystemExit(f"missing fmt or data chunk in {src}")

audio_fmt, channels, sample_rate, byte_rate, block_align, bps = struct.unpack("<HHIIHH", fmt_payload[:16])
frame_bytes = channels * (bps // 8)
speech_frames = len(data_payload) // frame_bytes
silence_frames = round(sample_rate * silence_ms / 1000.0)
new_data = data_payload + (b"\x00" * (silence_frames * frame_bytes))

# Keep the original fmt chunk bytes verbatim (16 bytes for PCM/IEEE float).
fmt_chunk = b"fmt " + struct.pack("<I", len(fmt_payload)) + fmt_payload
if len(fmt_payload) & 1:
    fmt_chunk += b"\x00"
data_chunk = b"data" + struct.pack("<I", len(new_data)) + new_data
riff_body = b"WAVE" + fmt_chunk + data_chunk
out = b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body
with open(dst, "wb") as f:
    f.write(out)

speech_ms = int(round(speech_frames * 1000.0 / sample_rate))
period_ms = int(round((speech_frames + silence_frames) * 1000.0 / sample_rate))
print(f"{speech_ms} {period_ms}")
PY
}

seed_support_dir() {
  local support_dir="$1"
  local model_id="$2"
  mkdir -p "$support_dir"
  : > "$support_dir/onboarding-complete"
  cat > "$support_dir/settings.json" <<JSON
{
  "enable_on_launch": true,
  "release_microphone_while_idle": false,
  "sound_effects": false,
  "show_dock_icon": false,
  "dictation_hotkey": { "keys": [{ "code": 80, "label": "F19" }] },
  "paste_last_hotkey": null,
  "capture": { "enabled": true, "hotkey": { "keys": [{ "code": 79, "label": "F18" }] } },
  "history_retention": "forever",
  "migrations": [
    "scrawl-capture-settings",
    "scrawl-routing-settings",
    "annotate-on-by-default",
    "anomaly-hex-identity",
    "streaming-english-model"
  ],
  "transcription": {
    "model": "${model_id}",
    "language": "en"
  }
}
JSON
}

launch_app() {
  local bin="$1"
  local support_dir="$2"
  local hf_cache="$3"
  local fixture_wav="$4"
  local local_bundle="$5"
  local unsupported="$6"
  local log_prefix="$7"

  mkdir -p "$(dirname "$log_prefix")"
  (
    unset_hex_env
    export HEX_APPLICATION_SUPPORT_DIR="$support_dir"
    export HEX_DISABLE_UPDATES=1
    export HF_HUB_CACHE="$hf_cache"
    export HEX_AUDIO_FIXTURE="$fixture_wav"
    if [ -n "$local_bundle" ]; then
      export HEX_COHERE_METAL_LOCAL_BUNDLE="$local_bundle"
    fi
    if [ "$unsupported" = "1" ]; then
      export HEX_COHERE_METAL_UNSUPPORTED=1
    fi
    exec "$bin" app --device "Audio fixture"
  ) >"${log_prefix}.stdout.log" 2>"${log_prefix}.stderr.log" &

  ACTIVE_PID=$!
  ACTIVE_BIN="$bin"
  ACTIVE_SUPPORT="$support_dir"
  ACTIVE_HF="$hf_cache"
  ACTIVE_FIXTURE="$fixture_wav"
  ACTIVE_BUNDLE="$local_bundle"
  ACTIVE_UNSUPPORTED="$unsupported"

  local deadline=$((SECONDS + 45))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ! kill -0 "$ACTIVE_PID" 2>/dev/null; then
      echo "ERROR: app exited prematurely (pid $ACTIVE_PID). stderr tail:" >&2
      tail -n 40 "${log_prefix}.stderr.log" >&2 || true
      exit 1
    fi
    if [ -f "$support_dir/local-api.json" ]; then
      if run_clean_env "$support_dir" "$hf_cache" "$fixture_wav" "$local_bundle" "$unsupported" \
        "$bin" status --json >/dev/null 2>&1; then
        return 0
      fi
    fi
    sleep 0.25
  done
  echo "ERROR: timed out waiting for app local API at $support_dir/local-api.json" >&2
  tail -n 40 "${log_prefix}.stderr.log" >&2 || true
  exit 1
}

wait_ready() {
  local expected_model="$1"
  local expected_log_marker="$2"
  local log_offset="$3"
  local timeout_secs="$4"
  local require_fallback="${5:-}"
  local process_log="$ACTIVE_SUPPORT/logs/process.log"

  local deadline=$((SECONDS + timeout_secs))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ! kill -0 "$ACTIVE_PID" 2>/dev/null; then
      echo "ERROR: app crashed while waiting for readiness" >&2
      exit 1
    fi
    local status_json
    status_json=$(run_clean_env "$ACTIVE_SUPPORT" "$ACTIVE_HF" "$ACTIVE_FIXTURE" "$ACTIVE_BUNDLE" "$ACTIVE_UNSUPPORTED" \
      "$ACTIVE_BIN" status --json 2>/dev/null || true)
    if [ -n "$status_json" ]; then
      if python3 - "$status_json" "$expected_model" "$expected_log_marker" "$process_log" "$log_offset" "$require_fallback" <<'PY'
import json, os, sys

status = json.loads(sys.argv[1])
expected_model = sys.argv[2]
marker = sys.argv[3]
log_path = sys.argv[4]
offset = int(sys.argv[5])
require_fallback = sys.argv[6]

model = status.get("model") or {}
listener = status.get("listener") or {}
if model.get("error"):
    print(f"MODEL_ERROR: {model['error']}", file=sys.stderr)
    sys.exit(2)
if model.get("id") != expected_model:
    sys.exit(1)
if model.get("preparing") is not None:
    sys.exit(1)
if require_fallback:
    fb = model.get("fallback") or {}
    if fb.get("id") != require_fallback:
        sys.exit(1)
else:
    if not model.get("installed"):
        sys.exit(1)
if not listener.get("running"):
    sys.exit(1)
if not os.path.exists(log_path):
    sys.exit(1)
with open(log_path, "rb") as f:
    raw = f.read()
full = raw.decode("utf-8", errors="replace")
tail = raw[offset:].decode("utf-8", errors="replace")
if "HEX_AUDIO_FIXTURE replaces the microphone" not in full:
    sys.exit(1)
if marker and marker not in tail:
    sys.exit(1)
sys.exit(0)
PY
      then
        # Give any post-load prewarm a brief moment to settle.
        sleep 0.5
        return 0
      else
        rc=$?
        if [ "$rc" -eq 2 ]; then
          echo "ERROR: model preparation failed; status: $status_json" >&2
          exit 1
        fi
      fi
    fi
    sleep 0.5
  done
  echo "ERROR: timed out waiting for model '$expected_model' (marker: '$expected_log_marker')" >&2
  run_clean_env "$ACTIVE_SUPPORT" "$ACTIVE_HF" "$ACTIVE_FIXTURE" "$ACTIVE_BUNDLE" "$ACTIVE_UNSUPPORTED" \
    "$ACTIVE_BIN" status --json >&2 || true
  tail -n 40 "$process_log" >&2 || true
  exit 1
}

run_dictation_series() {
  local label="$1"
  local count="$2"
  local speech_ms="$3"
  local period_ms="$4"
  local out_jsonl="$5"
  local idle_before="${6:-0}"
  local process_log="$ACTIVE_SUPPORT/logs/process.log"

  : > "$out_jsonl"
  if [ "$idle_before" -gt 0 ]; then
    echo "  [$label] idling ${idle_before}s before cold dictation..."
    sleep "$idle_before"
  fi

  local idx
  for idx in $(seq 1 "$count"); do
    local log_offset=0
    if [ -f "$process_log" ]; then
      log_offset=$(wc -c < "$process_log" | tr -d ' ')
    fi

    # Align dictation start to 150 ms before the sentence begins (inside the 2 s trailing silence).
    python3 - "$process_log" "$period_ms" <<'PY'
import datetime, re, sys, time

log_path, period_ms = sys.argv[1], int(sys.argv[2])
text = open(log_path, "r", encoding="utf-8", errors="replace").read()
matches = re.findall(r"(\d{4}-\d{2}-\d{2}T[\d:.]+Z).*HEX_AUDIO_FIXTURE replaces the microphone", text)
if not matches:
    raise SystemExit("HEX_AUDIO_FIXTURE open timestamp not found in process.log")
ts = matches[-1].replace("Z", "+00:00")
opened_ms = datetime.datetime.fromisoformat(ts).timestamp() * 1000.0
lead_ms = 150.0
now_ms = time.time() * 1000.0
into = (now_ms - opened_ms) % period_ms
target = period_ms - lead_ms
wait_ms = (target - into) % period_ms
if wait_ms < 50.0:
    wait_ms += period_ms
time.sleep(wait_ms / 1000.0)
PY

    local start_reply start_rc=0
    start_reply=$(run_clean_env "$ACTIVE_SUPPORT" "$ACTIVE_HF" "$ACTIVE_FIXTURE" "$ACTIVE_BUNDLE" "$ACTIVE_UNSUPPORTED" \
      "$ACTIVE_BIN" dictation start --json 2>&1) || start_rc=$?
    if [ "$start_rc" -ne 0 ]; then
      echo "ERROR: [$label #$idx] dictation start exited $start_rc: $start_reply" >&2
      return "$start_rc"
    fi
    python3 - "$start_reply" <<'PY'
import json, sys
r = json.loads(sys.argv[1])
if r.get("status") != "done":
    raise SystemExit(f"dictation start failed: {r}")
PY

    # Wait 150 ms leading silence + speech_ms + STOP_AFTER_MS of trailing
    # silence. 0 stops as speech ends, before any pause can seal a chunk.
    python3 - "$speech_ms" "$STOP_AFTER_MS" <<'PY'
import sys, time
time.sleep((150 + int(sys.argv[1]) + int(sys.argv[2])) / 1000.0)
PY

    local stop_reply stop_rc=0
    stop_reply=$(run_clean_env "$ACTIVE_SUPPORT" "$ACTIVE_HF" "$ACTIVE_FIXTURE" "$ACTIVE_BUNDLE" "$ACTIVE_UNSUPPORTED" \
      "$ACTIVE_BIN" dictation stop --print --json 2>&1) || stop_rc=$?
    if [ "$stop_rc" -ne 0 ]; then
      echo "ERROR: [$label #$idx] dictation stop --print exited $stop_rc: $stop_reply" >&2
      return "$stop_rc"
    fi

    # Parse reply + appended process.log lines for timings.
    python3 - "$label" "$idx" "$stop_reply" "$process_log" "$log_offset" "$out_jsonl" "$EXPECTED_TEXT" <<'PY'
import json, re, sys, time

label, idx, stop_raw, log_path, offset, out_jsonl, expected_text = (
    sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5]), sys.argv[6], sys.argv[7]
)
reply = json.loads(stop_raw)
if reply.get("status") != "transcript" or not reply.get("text"):
    raise SystemExit(f"[{label} #{idx}] stop --print failed: {reply}")
transcript = reply["text"]

# Poll up to 4s for the `dictation pipeline completed` log line.
ansi = re.compile(r"\x1b\[[0-9;]*m")
deadline = time.time() + 4.0
pipe_line = None
cohere_line = None
dictation_line = None
while time.time() < deadline:
    with open(log_path, "rb") as f:
        f.seek(offset)
        chunk = f.read().decode("utf-8", errors="replace")
    clean = ansi.sub("", chunk)
    for line in clean.splitlines():
        if "transcribed clip with cohere-metal" in line:
            cohere_line = line
        if "transcribed dictation " in line:
            dictation_line = line
        if "dictation pipeline completed" in line:
            pipe_line = line
    if pipe_line is not None:
        break
    time.sleep(0.025)

if pipe_line is None:
    raise SystemExit(f"[{label} #{idx}] missing 'dictation pipeline completed' in process.log")

def extract_kv(line, key):
    if not line:
        return None
    m = re.search(rf"\b{re.escape(key)}=([^\s]+)", line)
    if not m:
        return None
    val = m.group(1).strip('"')
    return int(val) if val.isdigit() else val

rec = {
    "label": label,
    "run": idx,
    "transcript": transcript,
    "model": extract_kv(pipe_line, "model"),
    "runtime": extract_kv(pipe_line, "runtime"),
    "source": extract_kv(dictation_line, "source"),
    "audio_ms": extract_kv(pipe_line, "audio_ms"),
    "inference_ms": extract_kv(pipe_line, "inference_ms"),
    "transcribe_ms": extract_kv(cohere_line, "transcribe_ms"),
    "total_ms": extract_kv(pipe_line, "total_ms"),
    "release_to_text_ms": extract_kv(pipe_line, "release_to_text_ms"),
}

if expected_text:
    def norm(s):
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", s.lower())).strip()
    if norm(transcript) != norm(expected_text):
        raise SystemExit(
            f"[{label} #{idx}] transcript mismatch:\n  got:      {transcript!r}\n  expected: {expected_text!r}"
        )

with open(out_jsonl, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec) + "\n")

t_str = f" transcribe_ms={rec['transcribe_ms']}" if rec["transcribe_ms"] is not None else ""
rt_str = f" runtime={rec['runtime']}" if rec["runtime"] is not None else ""
src_str = f" source={rec['source']}" if rec["source"] is not None else ""
print(
    f"  [{label} #{idx:02d}] audio_ms={rec['audio_ms']} inference_ms={rec['inference_ms']}"
    f"{t_str} total_ms={rec['total_ms']}{rt_str}{src_str} | {transcript}"
)
PY
  done
}

echo "=== Hex cohere-metal end-to-end acceptance ==="
echo "Work directory: $WORK_DIR"
echo "Repo root:      $ROOT"
echo "Fixture:        $FIXTURE"
echo "Local bundle:   $LOCAL_BUNDLE"
echo "Target dir:     $TARGET_DIR"
echo "Upstream ref:   $UPSTREAM_REF"
echo "Toolchain:      $TOOLCHAIN"
echo ""

# ---------------------------------------------------------------------------
# Step 1: Isolation preflight (before any launch)
# ---------------------------------------------------------------------------
echo "=== Step 1: Isolation preflight ==="
BEFORE_TXT="$WORK_DIR/before.txt"
AFTER_TXT="$WORK_DIR/after.txt"
snapshot_isolation "$BEFORE_TXT"
echo "Recorded preflight snapshot: $BEFORE_TXT ($(wc -l < "$BEFORE_TXT" | tr -d ' ') lines)"
grep -E '^===|ABSENT|EXISTS|NOT_A_SYMLINK|^/' "$BEFORE_TXT" | head -n 30 || true
echo ""

# ---------------------------------------------------------------------------
# Step 2: Build release "Hex Test.app" once, copy outside build tree, verify
# ---------------------------------------------------------------------------
echo "=== Step 2: Build release Hex Test.app and copy outside build tree ==="
if [ -n "$REUSE_APP" ]; then
  if [ ! -d "$REUSE_APP" ]; then
    echo "ERROR: --reuse-app directory not found: $REUSE_APP" >&2
    exit 2
  fi
  echo "Reusing already-built app bundle: $REUSE_APP"
  BUILT_APP="$REUSE_APP"
else
  if [ ! -e "$ROOT/target" ] && [ "$TARGET_DIR" != "$ROOT/target" ]; then
    ln -sfn "$TARGET_DIR" "$ROOT/target"
  fi

  HEX_TEST_BUILD=1 \
  HEX_LOCAL_BUILD=1 \
  RUSTUP_TOOLCHAIN="$TOOLCHAIN" \
  CARGO_TARGET_DIR="$TARGET_DIR" \
    "$ROOT/scripts/build-app.sh"

  BUILT_APP="$ROOT/target/app/Hex Test.app"
fi
COPY_DIR="$WORK_DIR/app-copy"
APP_COPY="$COPY_DIR/Hex Test.app"
mkdir -p "$COPY_DIR"
ditto "$BUILT_APP" "$APP_COPY"

codesign --verify --deep --strict "$APP_COPY"
BUNDLE_ID=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$APP_COPY/Contents/Info.plist")
echo "Copied app:         $APP_COPY"
echo "CFBundleIdentifier: $BUNDLE_ID"
if [ "$BUNDLE_ID" != "anomaly.hex.test" ]; then
  echo "ERROR: expected CFBundleIdentifier anomaly.hex.test, got $BUNDLE_ID" >&2
  exit 1
fi
KERNELS_FILE="$APP_COPY/Contents/Resources/CohereMetalKernels/Kernels.metal"
if [ ! -f "$KERNELS_FILE" ]; then
  echo "ERROR: missing $KERNELS_FILE" >&2
  exit 1
fi
echo "Verified kernels:   $KERNELS_FILE"
FORK_BIN="$APP_COPY/Contents/MacOS/hex"
echo ""

# Prepare padded speech fixture once in $H
H1="$WORK_DIR/h-fork"
mkdir -p "$H1/hex-data" "$H1/hf"
SPEECH_WAV="$H1/speech.wav"
read -r SPEECH_MS PERIOD_MS < <(prepare_padded_wav "$FIXTURE" "$SPEECH_WAV" "$SILENCE_MS")
echo "Prepared fixture: $SPEECH_WAV (speech_ms=$SPEECH_MS, silence_ms=$SILENCE_MS, period_ms=$PERIOD_MS)"
echo ""

# ---------------------------------------------------------------------------
# Step 3: cohere-metal dictations (10 warm + 1 cold after 20s idle)
# ---------------------------------------------------------------------------
echo "=== Step 3: cohere-metal dictations ($RUNS runs + 1 cold after ${IDLE_SECS}s idle) ==="
seed_support_dir "$H1/hex-data" "cohere_transcribe_2_nano_metal"
if [ -n "$SEED_MODELS" ]; then
  # APFS clones: no extra disk, and no download for models already fetched.
  cp -cR "$SEED_MODELS"/. "$H1/hex-data/models/"
  rm -f "$H1/hex-data/models/.download.lock"
fi
launch_app "$FORK_BIN" "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" "$H1/app"

# Install cohere-metal bundle from local cache if not already installed.
if ! run_clean_env "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" \
  "$FORK_BIN" status --json | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin)["model"]["installed"] else 1)'; then
  echo "Installing cohere_transcribe_2_nano_metal from local bundle..."
  run_clean_env "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" \
    "$FORK_BIN" model install cohere_transcribe_2_nano_metal --language en --json
fi

wait_ready "cohere_transcribe_2_nano_metal" "loaded cohere-metal transcription model" 0 120

# Confirm kernels resolved: inside an .app the bridge looks only in the
# copy's Contents/Resources, and it logs only when they are missing.
if grep -qF "[hex-cohere-metal] kernels folder: not found" "$H1/app.stderr.log"; then
  echo "ERROR: kernels folder did not resolve inside the copy's Contents/Resources!" >&2
  exit 1
fi
[ -f "$APP_COPY/Contents/Resources/CohereMetalKernels/Kernels.metal" ]

COHERE_WARM_JSONL="$WORK_DIR/step3-cohere-warm.jsonl"
COHERE_COLD_JSONL="$WORK_DIR/step3-cohere-cold.jsonl"
run_dictation_series "cohere-metal" "$RUNS" "$SPEECH_MS" "$PERIOD_MS" "$COHERE_WARM_JSONL" 0
run_dictation_series "cohere-metal-cold" 1 "$SPEECH_MS" "$PERIOD_MS" "$COHERE_COLD_JSONL" "$IDLE_SECS"
echo ""

# ---------------------------------------------------------------------------
# Step 4: Switch to transcribe.cpp (cohere_transcribe_2_nano) while running
# ---------------------------------------------------------------------------
echo "=== Step 4: Switch to transcribe.cpp (cohere_transcribe_2_nano) ==="
LOG_OFFSET_STEP4=$(wc -c < "$H1/hex-data/logs/process.log" | tr -d ' ')
echo "Requesting switch/download of cohere_transcribe_2_nano (en)..."
run_clean_env "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" \
  "$FORK_BIN" model install cohere_transcribe_2_nano --language en --json

wait_ready "cohere_transcribe_2_nano" "prewarmed transcription model" "$LOG_OFFSET_STEP4" 600
# Wait briefly for prewarm to complete if still in progress.
sleep 2

FORK_GGUF_JSONL="$WORK_DIR/step4-fork-gguf.jsonl"
run_dictation_series "fork-gguf" "$RUNS" "$SPEECH_MS" "$PERIOD_MS" "$FORK_GGUF_JSONL" 0

# Extra series on the same running app: switch model, apply settings, dictate.
# A spec's settings stay set for the specs after it, so give each its values.
COMPARE_JSONLS=()
for spec in ${COMPARES[@]+"${COMPARES[@]}"}; do
  IFS='|' read -r c_label c_model c_settings <<< "$spec"
  echo "=== Compare: $c_label ($c_model${c_settings:+; $c_settings}) ==="
  if [ -n "$c_settings" ]; then
    IFS=',' read -ra c_pairs <<< "$c_settings"
    for pair in "${c_pairs[@]}"; do
      run_clean_env "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" \
        "$FORK_BIN" settings set "${pair%%=*}" "${pair#*=}" --json > /dev/null
    done
  fi
  run_clean_env "$H1/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "0" \
    "$FORK_BIN" model install "$c_model" --language en --json > /dev/null
  wait_ready "$c_model" "" 0 600
  sleep 3
  COMPARE_JSONLS+=("$WORK_DIR/compare-$c_label.jsonl")
  run_dictation_series "$c_label" "$RUNS" "$SPEECH_MS" "$PERIOD_MS" "$WORK_DIR/compare-$c_label.jsonl" 0
done
if [ "${#COMPARE_JSONLS[@]}" -gt 0 ]; then
  echo "=== Compare summary (inference_ms is the work left after release) ==="
  python3 - "$COHERE_WARM_JSONL" "$FORK_GGUF_JSONL" "${COMPARE_JSONLS[@]}" <<'PY'
import collections, json, os, statistics, sys
for path in sys.argv[1:]:
    rows = [json.loads(line) for line in open(path)]
    inf = [r["inference_ms"] for r in rows if r.get("inference_ms") is not None]
    tot = [r["total_ms"] for r in rows if r.get("total_ms") is not None]
    sources = collections.Counter(r.get("source") for r in rows)
    name = os.path.basename(path).removesuffix(".jsonl")
    print(f"  {name:34s} n={len(rows):2d} inference_ms med={statistics.median(inf):.0f} "
          f"max={max(inf)} | total_ms med={statistics.median(tot):.0f} | sources={dict(sources)}")
PY
fi

quit_active_app
echo ""

if [ "$COMPARE_ONLY" -eq 0 ]; then
# ---------------------------------------------------------------------------
# Optional: Keep-warm real-model test (runs before Step 5 so nothing rebuilds after Step 5)
# ---------------------------------------------------------------------------
if [ "$RUN_KEEP_WARM_TEST" -eq 1 ]; then
  echo "=== Keep-warm real-model test ==="
  WARM_SUPPORT="$WORK_DIR/warm-test-data"
  mkdir -p "$WARM_SUPPORT"
  (
    unset_hex_env
    export HEX_APPLICATION_SUPPORT_DIR="$WARM_SUPPORT"
    export HEX_DISABLE_UPDATES=1
    export HEX_COHERE_METAL_LOCAL_BUNDLE="$LOCAL_BUNDLE"
    export HEX_COHERE_METAL_TEST_WAV="$FIXTURE"
    export RUSTUP_TOOLCHAIN="$TOOLCHAIN"
    export CARGO_TARGET_DIR="$TARGET_DIR"
    cd "$ROOT"
    cargo test --locked --bin hex -- cohere_metal::warm::tests::keep_warm_reduces_idle_transcription_latency --ignored --nocapture
  )
  echo ""
fi

# ---------------------------------------------------------------------------
# Step 5: Upstream parity for GGUF (temporary worktree at $UPSTREAM_REF)
# ---------------------------------------------------------------------------
echo "=== Step 5: Upstream parity for GGUF ($UPSTREAM_REF) ==="
UPSTREAM_WT="$WORK_DIR/upstream"
# Its own target dir: Cargo hashes workspace members without their path, so
# upstream's build script would otherwise replace the fork's in the shared
# dir and the next fork build would link without the cohere-metal bridge.
UPSTREAM_TARGET_DIR="${TARGET_DIR%/}-upstream"
git -C "$ROOT" worktree add --detach "$UPSTREAM_WT" "$UPSTREAM_REF"

MACOSX_DEPLOYMENT_TARGET=15.0 \
HEX_TEST_BUILD=1 \
HEX_LOCAL_BUILD=1 \
RUSTUP_TOOLCHAIN="$TOOLCHAIN" \
CARGO_TARGET_DIR="$UPSTREAM_TARGET_DIR" \
  cargo build --locked --release --bin hex \
    --config "env.HEX_TEST_BUILD='1'" \
    --config "env.HEX_LOCAL_BUILD='1'" \
    --manifest-path "$UPSTREAM_WT/Cargo.toml"

UPSTREAM_BIN="$WORK_DIR/upstream-hex"
cp "$UPSTREAM_TARGET_DIR/release/hex" "$UPSTREAM_BIN"
chmod +x "$UPSTREAM_BIN"

H2="$WORK_DIR/h-upstream"
mkdir -p "$H2/hex-data"
seed_support_dir "$H2/hex-data" "cohere_transcribe_2_nano"
# Copy already-downloaded GGUF (and VAD/receipts) from $H1 so there is no second download.
cp -R "$H1/hex-data/models" "$H2/hex-data/models"
rm -rf "$H2/hex-data/models/cohere-metal-nano-q8q4"

launch_app "$UPSTREAM_BIN" "$H2/hex-data" "$H1/hf" "$SPEECH_WAV" "" "0" "$H2/app"
wait_ready "cohere_transcribe_2_nano" "prewarmed transcription model" 0 120
sleep 2

UPSTREAM_GGUF_JSONL="$WORK_DIR/step5-upstream-gguf.jsonl"
run_dictation_series "upstream-gguf" "$RUNS" "$SPEECH_MS" "$PERIOD_MS" "$UPSTREAM_GGUF_JSONL" 0

quit_active_app
git -C "$ROOT" worktree remove --force "$UPSTREAM_WT"
UPSTREAM_WT=""
echo ""

# ---------------------------------------------------------------------------
# Step 6: Unsupported Mac fallback (HEX_COHERE_METAL_UNSUPPORTED=1)
# ---------------------------------------------------------------------------
echo "=== Step 6: Unsupported Mac (HEX_COHERE_METAL_UNSUPPORTED=1) ==="
H3="$WORK_DIR/h-unsupported"
mkdir -p "$H3/hex-data"
seed_support_dir "$H3/hex-data" "cohere_transcribe_2_nano_metal"
cp -R "$H1/hex-data/models" "$H3/hex-data/models"
rm -rf "$H3/hex-data/models/cohere-metal-nano-q8q4"

launch_app "$FORK_BIN" "$H3/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "1" "$H3/app"
wait_ready "cohere_transcribe_2_nano_metal" "prewarmed transcription model" 0 120 "cohere_transcribe_2_nano"
sleep 2

MODEL_LIST_JSON=$(run_clean_env "$H3/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "1" "$FORK_BIN" model list --json)
STATUS_UNSUP_JSON=$(run_clean_env "$H3/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "1" "$FORK_BIN" status --json)
SETTINGS_UNSUP_JSON=$(run_clean_env "$H3/hex-data" "$H1/hf" "$SPEECH_WAV" "$LOCAL_BUNDLE" "1" "$FORK_BIN" settings get transcription --json)

echo "Unsupported status.model: $(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1])["model"]))' "$STATUS_UNSUP_JSON")"
echo "Unsupported settings.transcription: $SETTINGS_UNSUP_JSON"

python3 - "$MODEL_LIST_JSON" "$STATUS_UNSUP_JSON" <<'PY'
import json, sys

models = json.loads(sys.argv[1]).get("models", [])
ids = [m["id"] for m in models]
if "cohere_transcribe_2_nano_metal" in ids:
    raise SystemExit("FAIL: cohere_transcribe_2_nano_metal appeared in model list while unsupported")
print(f"Verified model list omits cohere_transcribe_2_nano_metal ({len(ids)} models listed)")

status = json.loads(sys.argv[2])
m = status["model"]
fb = m.get("fallback") or {}
assert m.get("id") == "cohere_transcribe_2_nano_metal", f"expected saved id cohere_transcribe_2_nano_metal, got {m}"
assert fb.get("id") == "cohere_transcribe_2_nano", f"expected fallback cohere_transcribe_2_nano, got {fb}"
assert fb.get("reason") == "unsupported", f"expected fallback reason unsupported, got {fb}"
print(f"Verified status reports fallback: {fb}")
PY

UNSUP_JSONL="$WORK_DIR/step6-unsupported.jsonl"
run_dictation_series "unsupported-fallback" 1 "$SPEECH_MS" "$PERIOD_MS" "$UNSUP_JSONL" 0

quit_active_app

python3 - "$UNSUP_JSONL" "$H3/hex-data/settings.json" <<'PY'
import json, sys

rec = json.loads(open(sys.argv[1], "r", encoding="utf-8").read().splitlines()[0])
if rec.get("runtime") != "gguf":
    raise SystemExit(f"FAIL: expected runtime=gguf in unsupported fallback dictation, got {rec}")
print(f"Verified unsupported dictation used runtime={rec['runtime']} model={rec['model']}")

saved = json.loads(open(sys.argv[2], "r", encoding="utf-8").read())
saved_model = (saved.get("transcription") or {}).get("model")
if saved_model != "cohere_transcribe_2_nano_metal":
    raise SystemExit(f"FAIL: settings.json changed saved model to {saved_model!r}")
print(f"Verified saved settings.json preserves transcription.model={saved_model!r}")
PY
echo ""

# ---------------------------------------------------------------------------
# Summary & Parity Check (Steps 3, 4, 5)
# ---------------------------------------------------------------------------
echo "=== Summary & Parity Report ==="
python3 - "$COHERE_WARM_JSONL" "$COHERE_COLD_JSONL" "$FORK_GGUF_JSONL" "$UPSTREAM_GGUF_JSONL" <<'PY'
import json, statistics, sys

def load(path):
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]

cm_warm = load(sys.argv[1])
cm_cold = load(sys.argv[2])
fg = load(sys.argv[3])
ug = load(sys.argv[4])

def summarize(name, rows):
    inf = [r["inference_ms"] for r in rows if r["inference_ms"] is not None]
    tr = [r["transcribe_ms"] for r in rows if r["transcribe_ms"] is not None]
    tot = [r["total_ms"] for r in rows if r["total_ms"] is not None]
    aud = [r["audio_ms"] for r in rows if r["audio_ms"] is not None]
    parts = [
        f"n={len(rows)}",
        f"audio_ms med={statistics.median(aud):.1f}",
        f"inference_ms med={statistics.median(inf):.1f} max={max(inf)}",
    ]
    if tr:
        parts.append(f"transcribe_ms med={statistics.median(tr):.1f} max={max(tr)}")
    parts.append(f"total_ms med={statistics.median(tot):.1f} max={max(tot)}")
    print(f"  {name:20s}: " + " | ".join(parts))

summarize("cohere-metal (warm)", cm_warm)
summarize("cohere-metal (cold)", cm_cold)
summarize("fork GGUF", fg)
summarize("upstream GGUF", ug)

fg_texts = [r["transcript"] for r in fg]
ug_texts = [r["transcript"] for r in ug]
if fg_texts != ug_texts:
    raise SystemExit(f"FAIL: fork GGUF transcripts differ from upstream GGUF:\n  fork:     {fg_texts}\n  upstream: {ug_texts}")
print("Verified: fork GGUF transcripts == upstream GGUF transcripts on all runs.")

fg_med = statistics.median(r["inference_ms"] for r in fg)
ug_med = statistics.median(r["inference_ms"] for r in ug)
fg_spread = max(r["inference_ms"] for r in fg) - min(r["inference_ms"] for r in fg)
ug_spread = max(r["inference_ms"] for r in ug) - min(r["inference_ms"] for r in ug)
delta = fg_med - ug_med
pct = (delta / ug_med * 100.0) if ug_med else 0.0
print(
    f"GGUF inference_ms parity: fork med={fg_med:.1f}ms (spread {fg_spread}ms) vs "
    f"upstream med={ug_med:.1f}ms (spread {ug_spread}ms), delta={delta:+.1f}ms ({pct:+.1f}%)"
)
PY
echo ""

fi

# ---------------------------------------------------------------------------
# Step 7: Isolation postflight
# ---------------------------------------------------------------------------
echo "=== Step 7: Isolation postflight ==="
snapshot_isolation "$AFTER_TXT"
if ! diff -u "$BEFORE_TXT" "$AFTER_TXT"; then
  echo "ERROR: Isolation postflight detected changes between before.txt and after.txt!" >&2
  exit 1
fi
echo "Isolation postflight PASSED: diff before.txt after.txt is empty."
echo ""

# ---------------------------------------------------------------------------
# Step 8: Diff size
# ---------------------------------------------------------------------------
echo "=== Step 8: Diff size vs $UPSTREAM_REF ==="
echo "--- Upstream files touched ---"
git -C "$ROOT" diff --stat "$UPSTREAM_REF" -- . ':!native/cohere_metal' ':!src/cohere_metal'
echo ""
echo "--- New cohere_metal modules ---"
git -C "$ROOT" diff --stat "$UPSTREAM_REF" -- native/cohere_metal src/cohere_metal
echo ""
echo "ALL ACCEPTANCE CHECKS PASSED. Artifacts kept in: $WORK_DIR"
