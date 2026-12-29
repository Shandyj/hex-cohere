# Hex Metal local history import

`hex-library` is a one-way macOS helper. Hex Metal owns the canonical collection. The original clients keep their own databases, retention rules and views. This program has no capture, playback, UI, scheduler or network code. Run it as a separate executable so SQLite and Blood's bsqlite never open the same file in one process.

## Integration

Build from the repository root on macOS in a private staging directory.

```sh
swiftc -O -parse-as-library tools/hex_library/*.swift -lsqlite3 -o "$STAGE/hex-library"
```

Sign the helper as part of the app. Invoke it directly with argument vectors after explicit import consent, at idle. Do not race app-level delete, clear, retention changes, asynchronous audio publication or a second import. Disable scheduled sync before rollback. For initial migration, independently back up the destination and original stores, including committed WAL state and recordings, to verified owner-only storage. Check the dry-run counts before the first write.

```text
hex-library --profile ABS [--rust NAME ABS]... [--blood NAME ABS]... [--saved-sources]
            (--dry-run|--sync) [--audio] [--audit]
hex-library --profile ABS --rollback
```

* Use the physical, absolute Hex Metal profile ending in `/Library/Application Support/Hex Metal`. Hex Metal must already have created the v3 WAL database, transcript triggers, FTS5 index, statistics and settings. No target bootstrap or schema upgrade is performed. Use umask 077 when creating the app profile. The profile and any existing `recordings` must be 0700. Its `history.sqlite`, sidecars, helper lock and saved source list must be 0600. The helper creates its own private recordings directory lazily.
* Pass existing, distinct, non-overlapping directories. Use the physical path even for temporary fixtures. Components named `.` or `..`, symlinks, multiply linked files, foreign ownership and group/world writable roots or input files are refused. This assumes local, trusted, user-owned directories with private ACLs. Do not grant another process permission to replace directories in use. Source names are stable, case-sensitive, unique ASCII identifiers of 1–64 letters, digits, dots, underscores or hyphens. Never recycle a name for an unrelated store.
* `--rust` reads version 1 `history.json` and optionally `history-audio/<id>.wav`. `--blood` reads `history.sqlite` and optionally the linked `recordings/rec-<id>.wav`. Extra Rust fields, processing, kind, language and version history are retained in private provenance. The latest previous version supplies the Blood undo fields. Missing historical inference time is represented as zero. Cancelled entries and completely empty entries without audio are excluded. Blood's paste/history views do not implement Rust-specific kind filters.
* `--saved-sources` adds the fixed profile file `library-sources.json` to explicit sources. It is a JSON array of objects with exactly the inputs shown below. The caller creates it privately after consent. It is never written by the helper. Omit absent stores. Invalid or duplicate sources fail the invocation.
* `--audio` permits copying retained recordings. Without it, sync imports text and metadata and leaves prior recordings in place. Native future recording requires its own opt-in. Missing audio cannot be reconstructed. Only the two writers' mono PCM16 WAV layout with 44-byte header, 16 or 48 kHz rate, correct declared size and exact direct link is accepted. A relocated Blood archive with stale absolute links needs separate verification. No orphan WAV discovery or fallback to untrusted paths.
* `--dry-run` uses an online SQLite backup of the destination in memory and simulates the merge, including byte-cap checks and source hashes. No schema, lock file, source list or WAV is created on disk. Counts are prospective. Disk space, file publication and read-back verification still require the real operation.
* `--sync` skips unchanged sources using history, WAL, audio-directory, consent and retention stamps. Idle checks avoid a writer and per-file hashing. `--sync --audit` forces a full pass. Use this with `--audio` to recheck linked bytes, including in-place changes that leave directory timestamps unchanged. Dry runs always bypass the gate. The app owns time-based pruning and must refresh its cached History view after a change.
* `--rollback` targets the initial import, including an interrupted first pass. It removes unchanged helper-created rows and detaches verified helper-added recordings on pre-existing rows. It preserves native rows, local changes, subsequently revised entries, later imports and manual deletion tombstones. It verifies file identity and SHA-256 before deleting a helper copy. Review conflicts. This is a logical undo, leaving private tables, counts and SQLite sequences intact. A new explicit sync can import rolled-back rows again.

```json
[
  {"kind":"rust","name":"classic","root":"/example/hex"},
  {"kind":"rust","name":"test","root":"/example/hex-test"},
  {"kind":"blood","name":"earlier","root":"/example/older-profile"}
]
```

## Consistency and privacy

Rust snapshots pin one regular descriptor and verify identity, size and change timestamps before and after reading. A live Blood store uses an explicit SQLite read transaction, including committed WAL frames. SQLite may acquire normal read marks in the existing shared-memory index. A closed store without any sidecars is read as an immutable image with before/after stability checks. A detached WAL, lone SHM or rollback journal fails closed. Retry when the original app has successfully reopened or closed its own store. Never discard a sidecar to force an import.

The helper writes ordinary SQL to the owned profile. It leaves `user_version`, native triggers and settings intact. It checks schema and aggregate totals, verifies changed rows, and runs SQLite quick checks for initial import, audit and rollback. Its `hex_library_*` tables hold source and version hashes, per-origin metadata, conflict state, tombstones, pending file operations and the latest 256 completed run summaries. Treat the database as sensitive. A transcript deletion trigger clears corresponding metadata immediately. SQLite backups and free pages may retain older content.

Source name, format, ID and creation time identify a record. Identical creation time and exact raw and final text identify duplicates across sources. Different times stay distinct. Only an unchanged helper-owned record with a single source can advance automatically. Local edits, ambiguous matches and differing audio are preserved and reported as conflicts. Changes from shared sources are available in origin metadata. A disappearance from a successfully read source retires that origin without deleting the canonical copy. Omitted sources are untouched. A known deleted target, expired identity or removed audio link cannot be repopulated by routine sync. Retention Off pauses imports. Hex Metal handles pruning existing transcripts.

Audio is considered newest first within the 512 MiB linked-audio budget. Import never evicts an existing recording for space. The app still applies its own cap. Staging and SHA-256 read-back happen outside short transactions. Exclusive rename, pending-file recovery and conditional row checks protect existing files. A crash before a staging file is journalled can leave an empty private part file. No wildcard cleanup is performed. Retry a failed sync with the same sources or use rollback for a partial first pass. There is no distributed transaction across files and SQLite.

The sole output is one JSON object of integer counts. Exit 0 means the pass completed. Review `conflicts`, `tombstoned`, `expired`, `ignored`, `disappeared`, `missingAudio`, `unsafeAudio` and `cappedAudio` alongside `inserted`, `matched`, `updated`, `copiedAudio` and `copiedBytes`. Counts on error are provisional. Exit 64 indicates invalid arguments, 75 retryable contention or a changing snapshot, and 1 another failure. Retry at idle. Never log argument vectors, database contents or file paths.

## Synthetic verification

The coordinator should run this under the project's exclusive compute lock with private HOME, TMPDIR and caches. No fixture accepts a real profile or reads user recordings.

```sh
swiftc -parse-as-library -D HEX_LIBRARY_TESTS tools/hex_library/*.swift -lsqlite3 -o "$STAGE/hex-library-tests"
"$STAGE/hex-library-tests"
```

The standalone entry point uses a random temporary tree and removes it on normal exit. Success prints `{"errors":0,"suites":2}`. The fixtures cover an open uncheckpointed WAL, Rust JSON, prior versions, dry run, audio consent and equality, deduplication, FTS and counts, edits, conflicts, deletion, retention, stale origins, unsafe files, contention and rollback. Also check the signed helper against an isolated profile created by the actual Blood binary. Exercise bsqlite reopen, search, new dictation, deletion, statistics and a repeated sync. The synthetic suite uses system SQLite for both sides.
