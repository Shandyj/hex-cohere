# Hex Metal on the Blood branch

Use [the Mac installation and rollback guide](docs/hex-metal-packaging.md)
for this build. The fork owns a separate app, profile, signing identity and
update channel. Other copies of Hex keep their settings and data. Only the
arm64 macOS package is supported here.

## First use

Hold **Control + Shift + H** to dictate. Start with **Cohere Metal Full**
or choose **Cohere Metal Nano** in General for faster responses. Each has its
own pinned download. The GGUF choices in the same picker use transcribe.cpp.
Metal uses Swift with the matching kernels, one speech recogniser at a time,
and a CPU Silero detector for draft verification. A quiet pause can start a
draft. A final phrase that may have changed requires a fresh decode. Finish
speaking before releasing the keys. No recogniser can recover words spoken
after capture ends.

**Use Q** in Labs restores pause and release drafts, verification and prewarming.
The diagnostics and idle unload switches stay independent. The 29 MB
**Clean up speech** download is an optional English tagger. When cleanup is
enabled, number-only English takes can use deterministic conversion without
loading it. Other takes use the schema 3 tagger when ready. Mode exclusions,
cancellation, stale jobs and language gates still apply.

For English dictation, the British pass follows mode replacements and style
and precedes personal commands. It handles selected spellings, currencies,
dates and quantities with conservative name protection. Verbatim skips it.
It works independently of the tagger. For automatic detection, the mode
requires positive English evidence across accepted chunks, or a model
known to use English. Swift uses the configured language hint. Choose
English explicitly if needed. This is a targeted rule set, not a dictionary
or a guarantee about every proper name.

## One local history

The [library helper](tools/hex_library/README.md) imports Rust history v1
and Blood profile data into the native History window. Each app keeps
ownership of its own database. Configure existing source folders in an
owner-only `library-sources.json` in the Hex Metal profile. With **Sync local
Hex history** on in Labs, the app checks when idle, about once a minute
while open. It catches up after it reopens. History retention Off stops
imports. **Keep recordings** controls future recording and inclusion of
available audio on import. Both opt-ins default off on fresh profiles.
Turning them off preserves previously retained material. The 512 MiB local
recordings limit still applies.

Before the first import, close Hex Metal, take verified private backups
(including any committed WAL transactions), then use the helper's dry run,
sync and audit in that order. Review the counts. A known local deletion
blocks re-import. Deleting an entry from an older source leaves the
independent copy in Hex Metal. Conflicts preserve local edits. Disable sync
and close Hex Metal before using the helper's initial-import rollback.
It only reverses unchanged contributions from the first import. Keep
backups until the resulting library has been verified.

For a fresh, absent profile, [the preparation script](scripts/prepare-hex-profile.py)
uses the signed app's CLI in a temporary private directory. Supply verified
Rust snapshot folders with `--rust`, preferred profile first. It merges
vocabulary and sounds-like aliases, gives the first source priority for
conflicting default replacements and checks the saved result. Review the
two explicit flags `--keep-recordings` and `--sync` before enabling either.
The script refuses existing destinations. It leaves scripts, credentials,
hotkeys, app automation, model paths and permissions alone.

The [Rust reader](tools/hex_rust_view/README.md) produces a disposable view
for compatible Rust history CLI clients. It does not change their GUI history
or write back into a live Rust profile. Each view is a point-in-time copy.
Treat the entire profile, snapshots, views and their sidecars as sensitive.

## Settings coverage

| Area | Behaviour in this fork |
| --- | --- |
| Copy and paste | Imports clipboard preservation, copy only, return to app and cancellation preferences where represented |
| Text | Imports spoken formatting, symbols, filler and technical words and trailing period preferences |
| Capture | Imports the available meeting exclusions, menu timer, history stats and screenshot controls |
| Performance | Maps Rust pause drafting and unload timing. Adds release drafting, Silero, prewarm and diagnostics |
| Audio | Maps Bluetooth avoidance. Keeps the idle microphone closed on preparation |
| Other Rust Labs | Retains Blood's own UI and defaults. No blanket flag translation, Rust plug-in execution, ANE engine or automatic activation of experimental features |

## Release maintenance

[The pinned upstream input](release/blood-base.json) records the published
arm64 beta, associated GitHub run and source. Run
`python3 -IBS scripts/check-blood-release.py` for read-only reconciliation.
It checks publication time, Mac verification and publication jobs, source
ancestry, version, sequence and archive identity. An unreleased branch head
alone needs no release. Stop on missing or ambiguous evidence.

For a new beta, review the exact commit range, including build code,
dependencies, workflow changes, model behaviour and migrations. Merge only
the verified source on the local Blood branch. Preserve the fork identity,
increase the build counter, refresh the pin and version, then test and sign
into a fresh directory. Never replace an installed or running app. Keep
the preceding signed archive and the corresponding source commit.

The [on-device publisher](release/blood-publisher/ON-DEVICE.md) signs the
independent GitHub Blood prereleases and update manifest on the release Mac.
The app starts accepting that channel at build 4. The private Apple Development
variant stays offline. The upstream release workflow
is reserved for upstream. Do not run it for this fork. The [Blood publisher
template](release/blood-publisher/README.md) is inactive and requires
separate review on the trusted default branch. It accepts pinned, locally
built public packages and signs only update metadata. It uses a dedicated
Blood key, feed and prerelease tags. The Rust stable and dev channels stay
separate. Local development archives must stay private. Public signing,
Apple submission and GitHub release operations require separate approval.
