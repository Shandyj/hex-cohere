# Hex Metal for macOS

Hex Metal 4.0.0-beta.45.18 (build 18) is an arm64 menu bar app for macOS
26 or later. Use an M3 or newer Mac for the Swift engine (Apple GPU family 9
or later). Its bundle identifier is `com.shandyj.hex-metal.blood`.

Build 18 improves sentence endings and capitalisation in speech cleanup, lets
you hold Option to dictate during annotation, and keeps Mac text sharp at
fractional window sizes. The Metal engine and prefetch policy are unchanged.

Build 17 fixes double-tap locking, keyboard layout handling for dead keys,
and spacing for words picked up from the screen. File and annotation pastes wait for
the clipboard to settle. The Swift engine and prefetch settings are unchanged.

Build 16 accelerates Cohere Metal startup with persistent Metal binary archives,
lazy pipeline compilation, auto-cached zero-copy fastload tables in Caches,
parallel tokenizer setup, bounded Metal residency and cancellable background
read-ahead (`F_RDADVISE` + `MADV_WILLNEED`), removing the GPU-burning dummy
silence warm-up at load. Stock GGUF models on macOS also issue cancellable
background read-ahead on load to reduce cold push-to-talk first-clip wait.

Build 15 improves meeting detection for muted calls and browser tab changes,
groups the Modes controls and makes Updates searchable. The annotation pen
cursor appears on hover. In Auto mode, stock models can retry once on the
CPU after repeated GPU errors. Swift Metal Full and Nano stay on the GPU.

Build 14 introduced eight optional TinyASR packs on Mac, a one-pass option for long
dictations in Labs, an idle Unloaded indicator and shortcut delivery warnings.
New profiles start with Live Words and auto-submit off. Existing explicit
choices are preserved. Full and Nano retain Swift Metal drafts and Silero.
The one-pass option still respects the model’s maximum audio length.
The cleanup decoder now skips the fork’s final number conversion when
its configuration disables inverse text normalisation.

To control the running app from Terminal, set
`hex="/Applications/Hex Metal.app/Contents/MacOS/blood-hex"` and use
`"$hex" dictation toggle`, `"$hex" meetings record`, `"$hex" meetings stop`
or `"$hex" meetings copy-last`. The last command copies the latest available
meeting transcript as Markdown to the clipboard. These commands use the
running app’s control socket and accept `--json`.

Choose a backup in Microphone settings after selecting a primary input.
When Hex Metal switches to the backup during dictation, it transcribes the
replacement audio without reusing a draft from the primary microphone.
Hex Metal profiles keep automatic logging of standard error to disk disabled.

Capture settings flag shortcut conflicts and confirm shorter retention.
The recording microphone selection stays in sync with the recording controls.
Stock GPU backend recovery frees the model before a single reload and retry.
Swift Metal drafts keep their existing cancellation and fallback behaviour.

Capture History opens in a separate Mac window. Text recognition runs on
demand by default. Saving copied text and indexing screenshots are opt-in.
In the companion window, use Command-Plus or Command-Minus to zoom and
Command-0 to reset. Hex Metal remembers the zoom level across launches.

## GitHub releases

Use the **Hex Metal · Blood beta** prereleases on
[Shandyj/hex-cohere](https://github.com/Shandyj/hex-cohere/releases).
The default Latest download is for Rust. Build 4 is the first release with the
Blood update key. Install it manually once. This changes the signing identity,
so macOS may ask again for permissions. These packages use a dedicated
self-signed Hex Metal certificate. **Apple has not notarised them.** macOS
may block the first launch. Leave system protections enabled.

The hardened desktop links the Swift bridge and DSP directly into its
executable. This preserves library validation without an Apple Team ID.
Run `blood-hex --verify-metal-runtime` inside the signed bundle to check
the bridge, GPU support and kernel resources without loading any model.

Hex Metal checks hourly when idle. Quitting discards a staged update.
To install, use **Check for Updates…** in the menu bar, then choose the
offered version and **Restart to Update…**. The updater checks the signed
Blood feed, downloads the ZIP from the matching GitHub prerelease and checks
its digest, app identity, nested signatures, key, version and build before
swapping the bundle. It waits until activity finishes. Read the
[on-device publisher guide](../release/blood-publisher/ON-DEVICE.md) for
verification, packaging and recovery instructions.

## Install or roll back

1. Keep the DMG, ZIP and `SHA256SUMS` in the same folder. In Terminal, from
   that folder, run `shasum -a 256 -c SHA256SUMS`. Both files should say
   `OK`. Stop if either check fails.
2. Quit Hex Metal before replacing it. Keep a private copy of the previous
   signed app or archive. With the app stopped, also back up its complete
   `~/Library/Application Support/Hex Metal/` folder, including any SQLite
   sidecars. Keep that backup private. It can contain dictation history.
3. Open the DMG in Finder and drag **Hex Metal.app** onto **Applications**.
   Eject the image. Alternatively, extract the ZIP and move the whole app to
   Applications. Keep its name unchanged. Leave other Hex variants and their
   data in place.
4. Verify the installed copy with
   `codesign --verify --strict --deep "/Applications/Hex Metal.app"`.
   Open it from Applications. For first use, avoid running another dictation
   listener with the same shortcut. Check the app’s own permissions and model
   choice in Settings. Full and Nano speech packs and speech cleanup assets are
   separate from the installer. The small Silero detector is included.
5. To roll back, quit Hex Metal, archive the new app and profile separately,
   and restore the previous signed app. If a profile migration prevents a
   downgrade, restore the matching pre-upgrade folder while the app is still
   stopped. Keep the newer folder to preserve anything recorded since then.
   For a first install, removing just the stopped app leaves its profile intact.

## Private Apple Development packages

The private build commands below are for the local development Mac. An Apple Development signature
contains identifying public certificate information. Keep the app, archives
and receipts private. The default private commands do not export certificates or keys, change
trust, reset permissions, launch apps, install or publish anything. They skip
secure timestamping and notarisation. If macOS blocks the app, check the
identity and rebuild locally. Leave Gatekeeper and quarantine protections in
place. Apple-notarised distribution needs a separate
[Developer ID signing and notarisation process](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution).

## What’s New

After replacing the app, open it from Applications. On an existing profile,
the new build shows its release notes once the app is idle. Close the panel
with **Done**. To read them again, click the Hex Metal menu bar icon and
choose **What’s New…**. Notes are built into the app and work offline.

A fresh profile goes straight to onboarding. Checking for updates, downloading
an update, running a command, restarting the same build or rolling back to an
older one leaves the panel closed. If you skip builds, you see the notes for
the version you opened.

## First dictation

On a fresh profile, hold **Control + Shift + H** to dictate. Finish the last
word before letting go. Set a different shortcut in Settings if needed.
The app starts with the idle microphone and Paste Last shortcut off.

Choose a model in Settings. **Cohere Metal Full** is the first choice on
supported Macs. Select **Cohere Metal Nano** for lower latency. The stock
GGUF Nano uses a separate engine. Verified packs in existing Hex model
stores can be reused in place. Keep those files in place or download the
pack into Hex Metal. A switch waits for dictation to finish. A failed load
tries to restore the previous model. The new choice is saved on success.

In **General**, use **Clean up speech → Download** for the optional 29 MB
English cleanup model. Its switch controls cleanup on both Metal models.
Use **Keep recordings** to control storage of future audio.

Under **Labs → Cohere Metal**, the default Q preset enables adaptive pause
drafts, key-up drafts, CPU Silero verification and prewarming. A draft can
save time if the speaker has finished. When the tail is uncertain, the app
decodes the captured audio again. Turn off both drafts for ordinary decoding.
Idle unloading is off by default, with a 15-minute interval when enabled.
Diagnostics are opt-in. **Use Q** restores the four performance controls
without changing idle unloading or diagnostics.

With the app stopped, use the installed executable to inspect the preset
or turn off prewarming. Omit the final value to read any individual setting.

```sh
hex="/Applications/Hex Metal.app/Contents/MacOS/blood-hex"
"$hex" --setting metal_preset
"$hex" --setting metal_prewarm 0
"$hex" --setting metal_preset q
```

## Rebuild the private package

Use a reviewed checkout, Xcode with a macOS 26 or newer SDK, Python 3.9+ and
exactly one valid Apple Development signing identity in the local keychain.
Use the same identity on rebuilds. Run each phase serially from the repository
root. On a shared development Mac, use the coordinator’s exclusive compute lock
throughout each phase, with private temporary, home and cache directories.
Keep the Blood store warm and wait for previous workers to exit.

For each new package, review the Mac changes since the last shipped fork build.
Update `src/release_notes.blood` with one to four short paragraphs, separated by
literal `\n`, up to 140 characters each. Match its version to `HEX_VERSION` in
`src/main.blood` and `CFBundleShortVersionString` in `scripts/hex-metal/Info.plist`.
Increment `CFBundleVersion` across all upstream betas and use the same integer
for `RELEASE_NOTES_BUILD`. The build validates these notes against the bundle
metadata. Packaging checks the signed executable and both archived copies for
the exact text.

The base is the published Blood desktop beta 43
(`2ca4c9ee0807cba89fbdae8e8d9934a6a45b5a11`) with the fork’s source changes.
The macOS toolchain uses Blood 0.0.30, packages from
`c28f09053cb2fdabfd3bd6ee6aa8222ad3614309`, and the arm64 transcribe.cpp
0.6.0 prebuilt SDK `7547c1c`. Use the repository installer and bootstrap
on a new checkout with Rust 1.85 or later for the pinned TinyASR library
`c2e03f26442ab2e4b9e14c3919a85eede2f86d84`. Prepare the pinned engine once, or set
`COHERE_METAL_REPO` to an existing local Git repository containing the
commit and all its blobs.

```sh
set -eu
umask 077
./scripts/install-toolchain.sh
./scripts/bootstrap.sh
pin=7751b76f18fb2db27aea3417a72740ee1e74e704
git init --bare .toolchain/cohere-metal
git -C .toolchain/cohere-metal fetch --no-tags --depth=1 \
  https://github.com/BradleyFarquharson/cohere-metal.git "$pin"
git -C .toolchain/cohere-metal update-ref refs/heads/pinned "$pin"
```

The build and packaging phases consume local inputs. Set `detector` to an
absolute path to an existing regular file,
[`silero-vad-v6.2-F32.gguf`](https://huggingface.co/handy-computer/silero-vad-v6.2-gguf/tree/a9b2d61c20ae4ddf3644edb34969e8185a485448).
Only the 1,241,056-byte file with SHA-256
`0d871a800c420fdd5d1b17a3aea4296d1c39608f0ff4a9295eb76457eb1c88e6`
is accepted. The [MIT licence](https://huggingface.co/handy-computer/silero-vad-v6.2-gguf/blob/main/LICENSE)
and [conversion details](https://huggingface.co/handy-computer/silero-vad-v6.2-gguf/blob/main/NOTICE)
are covered in the bundled notices. No ASR weights or user profile belong in Git.

Set `signing_home` to the account’s original home before applying any isolated
build environment. It goes only to the package command, which passes it to
Apple’s identity and signing tools. Use a fresh absolute `out` directory
outside the checkout, owned by the current user with mode 0700.

```sh
set -eu
umask 077
signing_home="$HOME"
out="$(mktemp -d "$HOME/Hex-Metal-build.XXXXXX")"
: "${detector:?Set detector to the local absolute GGUF path first}"

HEX_HOST_TEST_JOBS=1 ./scripts/verify-dsp.sh --no-bench
./scripts/test-hex-metal-helpers.sh
./scripts/build-cohere.sh
HEX_METAL_SIGNING_HOME="$signing_home" python3 -B scripts/package-cohere.py app \
  --output "$out" --silero "$detector"
```

The build reads Swift and Metal files from the pinned Git objects and applies
the checked engine changes in a temporary directory. It compiles the Swift
bridge with whole-module optimisation, then the Blood release executable and
DSP library in sequence. `.build/cohere/build.json` records source and binary
digests, Git HEAD, compiler, SDK and package pins. The scripts reject source
drift between build and signing. Rebuild after editing sources. Build receipts
identify inputs even when the checkout contains local edits. Retain the exact
source separately because HEAD alone cannot reproduce uncommitted changes.

The app phase copies the tracked macOS resources, licences and the explicit
detector into a new bundle. It checks architectures, load paths, the seven
bridge exports and kernel digests. The Swift library sits beside
`Contents/MacOS/blood-hex`, DSP in `Contents/Frameworks`, and kernels under
`Contents/Resources/CohereMetalKernels`. The script signs both libraries and the three helpers
(`hex-library`, `hex-rust-view` and `hex-update`) before the bundle, using the hardened runtime and applying the repository’s
release entitlements only to the app. It verifies the sealed entitlements,
team, signing leaf, identifiers and strict nested signatures.

Run isolated smoke checks on the **intact signed bundle** before archiving.
The following minimal check uses no live audio. It checks the version only.
Check startup, restart, model selection and cleanup separately with synthetic
fixtures, a private database and socket, and a single ASR owner.

```sh
(
  set -eu
  profile="$(mktemp -d "$out/profile.XXXXXX")"
  export HOME="$profile" CFFIXED_USER_HOME="$profile" TMPDIR="$profile"
  export BLOOD_HEX_HOME="$profile/data" BLOOD_HEX_SILENT=1
  "$out/Hex Metal.app/Contents/MacOS/blood-hex" --version
)
HEX_METAL_SIGNING_HOME="$signing_home" python3 -B scripts/package-cohere.py archive --output "$out"
(cd "$out" && shasum -a 256 -c SHA256SUMS)
```

The ZIP contains the signed app alone. The DMG adds an Applications shortcut.
The archive phase checks the extracted ZIP, verifies the compressed image,
mounts it read-only without Finder interaction and detaches it. It compares
the file set, hashes, modes and signatures in each copy against the original.
A failed verification stops production of final archives. `verification.json`
records the app and `archive-verification.json` records the archive checks.
Keep these next to the outputs for local audit. The checksums are specific
to this build. Signatures and disk image metadata can vary on rebuilds.
