# Read a Hex Metal snapshot with the Rust history CLI

`hex-rust-view` makes a **one-use, private copy** of the current canonical
dictation library for a local reader. Run it only when the owner wants to
expose the retained text and audio to that reader. It never starts Hex,
contacts a service, changes settings in a live profile, imports data or
enables recording. It has no daemon or refresh loop.

**The normal Rust History panes do not gain these entries.** They still use
their own stores. Starting a GUI on the copy could write, prune and delete
files, start services or contact a running instance. Never point a GUI at
this directory. Never replace a live history, register a view as a sync
source, or persist the environment override. There is no reverse sync.

## Safe local check with both readers

Use known, trusted Rust executables with the interface described below.
Verify those builds support the override and read-only dispatch before
giving them personal data. The example assumes the three bundles have
their usual names in Applications. Adjust only the executable locations
for your installation. The two readers run sequentially, each in a fresh
temporary support root. Keep dictation, sync, pruning and edits idle until
the whole operation finishes.

**Never pipe the Rust command to a terminal, logger or network service.**
Even without `--raw`, its output contains final text. Its JSON can include
absolute recording paths. This example uses an already installed local
Python 3 interpreter as a private in-memory consumer. It checks each CLI
response against its own snapshot and emits only a reader label and counts.
It never opens or plays the WAVs. Run without shell tracing or recording.

```sh
python3 -I -B - 2>/dev/null <<'PY'
import json, os, pathlib, subprocess, tempfile

Path = pathlib.Path
profile = Path(os.environ["HOME"]) / "Library/Application Support/Hex Metal"
adapter = "/Applications/Hex Metal.app/Contents/MacOS/hex-rust-view"
readers = [
    ("stock", "/Applications/Hex.app/Contents/MacOS/hex"),
    ("cohere", "/Applications/Hex-Cohere-Metal.app/Contents/MacOS/hex"),
]

def require(condition):
    if not condition:
        raise ValueError()

def query(command, directory, env):
    proc = subprocess.run(command, cwd=directory, env=env, check=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL)
    return json.loads(proc.stdout)

def inspect(reader, parent):
    with tempfile.TemporaryDirectory(prefix="hex-view-", dir=parent) as name:
        private = Path(name)
        scratch = private / "scratch"
        scratch.mkdir(mode=0o700)
        view = scratch / "view"
        env = {"HOME": name, "TMPDIR": name, "PATH": "/usr/bin:/bin"}
        # The parent must remain empty until the adapter creates the view.
        result = query([adapter, "--profile", profile, "--output", view], private, env)
        require(result["errors"] == 0)
        env["HEX_APPLICATION_SUPPORT_DIR"] = str(view)
        data = query([reader, "history", "--json", "--raw", "--limit", "10000"], private, env)
        require(data["version"] == 1 and data["truncated"] is False)
        with (view / "history.json").open("rb") as file:
            saved = json.load(file)["entries"]
        saved.sort(key=lambda r: (r["timestamp_ms"], r["id"]), reverse=True)
        require(len(saved) == len(data["entries"]) == result["entries"])
        recordings = 0
        for row, original in zip(data["entries"], saved):
            for key in ("id", "timestamp_ms", "raw_text", "final_text", "kind", "application"):
                require(row.get(key) == original.get(key))
            if original.get("recording_bytes", 0):
                expected = view / "history-audio" / (str(original["id"]) + ".wav")
                require(row.get("recording") == str(expected))
                require(expected.stat().st_size == original["recording_bytes"])
                recordings += 1
            else:
                require("recording" not in row)
        require(recordings == result["recordings"])
        # A trusted local consumer can use data["entries"] here, before cleanup.
        return len(saved), recordings, result["missingAudio"]

try:
    os.umask(0o077)
    parent = Path(os.environ.get("TMPDIR", "/private/tmp")).resolve(strict=True)
    for label, executable in readers:
        entries, recordings, missing = inspect(executable, parent)
        print(json.dumps(dict(reader=label, entries=entries, recordings=recordings, missing=missing)))
except (Exception, KeyboardInterrupt):
    print('{"errors":1}')
    raise SystemExit(1)
PY
```

The example removes each private directory on success and normal exceptions.
An interrupted, killed or crashed process can leave private copies, including a
temporary database and WAL. Remove only the disposable directory you created,
including any hidden staging child. Never reuse it. Cleanup removes directory
entries and cannot guarantee secure erasure on a snapshotting filesystem. Use
local encrypted storage outside backups, cloud folders and shared locations.
Any saved projection goes stale immediately on a canonical edit, deletion or
expiry. Discard it and generate a new one before the next read.

## Adapter contract

```text
hex-rust-view --profile ABS --output ABS
```

- Use the physical canonical v3 directory ending in
  `/Library/Application Support/Hex Metal` as the profile. Use an absent
  output child in a **new empty** private directory outside any app or
  profile. The output directory itself is the Rust support override. Use
  physical paths even for temporary storage on macOS. Aliases such as
  `/tmp` and `/var` may be symlinks. Empty components and dot segments fail.
- The profile, recordings directory and private output parent must belong
  to this account with mode 0700. Inputs and outputs must be single-link
  regular files, mode 0600. No extended ACL grants on private objects.
  Ancestors must belong to this account or root and exclude group or world
  writes except sticky system directories. Use trusted, quiescent local
  locations. No protection against a malicious process running as the owner.
  The tool never fixes permissions, follows links or overwrites a destination.
- Only closed main files or stable main/WAL/SHM sets are accepted. Journals,
  unpaired sidecars, unstable or ambiguous WAL state and invalid schema fail
  closed. SQLite opens only a disposable copy with read-only and query-only
  access. Its reconstructed WAL index must match the source commit position,
  page count, checksums and salts. The source SHM is never copied or updated.
  Source identities, sizes and change times are checked again before publication.
  This is an offline consistency check, with no writer coordination or lock
  on a running app. Allow up to 2 GiB each for main and WAL.
- APFS file clones avoid duplicating data blocks when supported. Files with
  extended attributes or flags and unsupported clones use bounded byte copies.
  Copies must have distinct inodes and match the source byte-for-byte. The
  database copies are removed before the complete support root is published
  in one exclusive rename. The adapter prints one aggregate JSON line, never
  a path, original filename, text or error detail. Check the exit status and
  `errors`. On failure no new output is published. After a change or busy
  failure, discard scratch and retry at idle.

## What the Rust clients read

Audited local `fork/cohere-dev` at `aa3d29c75` and `origin/dev` at
`1ad87b26b`. In both, `src/main.rs` and `src/control/cli.rs` route bare
`history` to `src/control/transcript_cli.rs` before GUI, instance and process
logging setup. `src/app_paths.rs` honours `HEX_APPLICATION_SUPPORT_DIR` in
place of the normal stock or test root. `src/history.rs` reads the v1
snapshot directly, without the writable store's recovery or pruning.
`src/history/recordings.rs` resolves linked WAVs by positive numeric ID.
This is a source audit of these revisions. Older or different binaries may
behave differently. Never use `history clear`, `start`, `app`, a settings
command or a bare executable for this workflow.

| Canonical input | Disposable Rust v1 result |
| --- | --- |
| Current `transcripts` rows | `history.json` with `version=1`, increasing positive canonical IDs and `next_id=max(id)+1` (1 for empty). The CLI sorts by timestamp and then ID, newest first. Its default limit is 50, maximum 10,000. |
| `created_ms`, raw and final text | Exact Unix milliseconds and UTF-8 fields. Blank final with nonblank raw is cancelled in Blood. The Rust CLI drops the cancellation flag, so recovery text and audio are withheld. Wholly blank entries are also omitted. |
| Same millisecond and identical raw and final bytes | Keep the first ID, preferring a complete row with verified audio. Retain separate rows for different recording bytes. Different times or different bytes stay separate. |
| Application and model | Nonempty labels copied verbatim. A bundle ID stays a bundle ID. The generic v1 kind is `dictation`. Source-specific modes, undo versions, metadata, OCR, settings, vocabulary and helper tables are excluded. |
| `duration_ms`, `asr_ms`, positive `cleanup_ms` | `audio_ms`, `inference_ms`, `processing.latency_ms`. The generic processing label is `Processing`. Rust measures `total_ms` separately. Blood lacks that measurement, so the omitted field defaults to zero. The CLI omits timing and model fields from its result. |
| Retention | Default `forever`. Day, week and month use 24 h, 7 d and 30 d inclusive cutoffs in the adapter and the scratch settings. Off conservatively exports zero rows, even though the Rust reader alone would preserve earlier entries. The CLI can expire another row while reading. Recreate the view if the check fails across a cutoff. |
| Linked original WAV | Only a byte-exact canonical `recordings/rec-<id>.wav` path assertion, size and valid 44-byte mono PCM16 header at 16 or 48 kHz qualify. Data is never resampled or generated. Missing files count as `missingAudio` and leave text only. Malformed or unsafe links fail the projection. Unreferenced files are ignored. |
| Rust audio visibility | A positive `recording_bytes`, a matching `history-audio/<id>.wav` and `labs.keep_recordings` in scratch `settings.json` allow CLI JSON to include `recording`. Only that temporary setting changes. The CLI reports a path and does not establish playback or retranscription support. |

The adapter refuses oversized snapshots instead of truncating text or silently
losing older entries. Rust's store budgets are 10,000 entries, 16 KiB per
text field, 16 MiB aggregate text, 256 bytes per label and 512 MiB of
recordings. The v1 reader's encoded file limit also applies.

## Build and synthetic tests

Build separately from Blood and package the signed executable as
`Contents/MacOS/hex-rust-view`. In a private build environment with an
existing private stage and a physical temporary directory, run serially.

```sh
swiftc -O -parse-as-library tools/hex_rust_view/*.swift -lsqlite3 -o "$STAGE/hex-rust-view"
swiftc -O -parse-as-library -D HEX_RUST_VIEW_TESTS tools/hex_rust_view/*.swift -lsqlite3 -o "$STAGE/view-tests"
"$STAGE/view-tests"
```

The test entry point creates only synthetic databases and silent WAVs. It
exercises the adapter and an independent v1 decoder, including a live WAL,
closed stores, deletions, timestamps, duplicates, Unicode, cancellations,
retention, absent and malformed audio, permissions and failure cleanup.
It takes no user profile, opens no app and never invokes a Rust binary.
