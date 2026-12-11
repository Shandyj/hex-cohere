# Hex-Cohere-Metal

This unofficial Apple Silicon build follows [Hex dev](https://github.com/anomalyco/hex/tree/dev)
and [cohere-metal main](https://github.com/BradleyFarquharson/cohere-metal).
It compiles the upstream Swift engine and embeds the matching Metal kernels
in **Hex-Cohere-Metal.app**. It uses an independent update feed.

## Try it

- Download **Hex-Cohere-Metal-arm64.dmg** from the
  [latest release](https://github.com/Shandyj/hex-cohere/releases/latest).
  Drag **Hex-Cohere-Metal.app** to Applications and open it from there.
  The ZIP contains the same app. The app is ad-hoc signed without Apple
  notarization, so macOS may block it.
- Moving from Hex Test? Quit it first and install the new app manually once.
  Both use `anomaly.hex.test` and the same Hex Test settings, history and
  models. Run only one at a time. The official **Hex.app** stays separate.
- Choose **Cohere Transcribe 2 Nano (cohere-metal, 8-bit)** on macOS 26 or
  later with an Apple M3 or newer. Hex downloads the [pinned Nano export](https://huggingface.co/Xylene33/cohere-transcribe-2.0-nano-metal-q8q4/tree/606b4964f50c1a5682b8f0e3280401228a08e19d)
  on demand (about 486 MB). This community export of [Cohere's Apache 2.0 model](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
  uses a q8 encoder and q4 decoder. The [installer](src/cohere_metal/bundle.rs)
  checks all four sizes and SHA-256 hashes. The existing local export at
  `~/.cache/cohere-metal/nano-q8q4` still works and takes priority.
- Unsupported machines hide Metal and fall back to GGUF Nano for a saved
  Metal selection. No model conversion, Python or compiler is needed to
  install a release. Hex-Cohere-Metal does not install a CLI symlink.
- The engine stays warm during speech. Labs → Dictation → Transcribe in one
  go disables pause-based chunks across models. Long audio still respects the
  35-second limit per Cohere chunk.

## English dictation

All models automatically use [UK formatting](src/dictation/processor/uk_style.rs)
for English speech, including English identified by Detect. The rule runs after
dictation style and before personal transformations. It also works with
**Clean up what I say** off. Verbatim, unprocessed dictation, typed input and
speech in other or unidentified languages skip the automatic rule.

The formatter writes amounts such as **£12.50** and **50p**, dates such as
**the 21st of June**, and spellings such as **cancelled** and **travelling**.
It removes quotes around short capitalised names. It leaves phrases like
**5 pounds of flour** and **on the second floor** alone. No config file is
required. For speech, the built-in rule replaces any old `uk-style` script
step without changing saved settings.

When schema 3 cleanup is enabled, the Swift cohere-metal model also uses
the [Parakeet cleanup profile](src/dictation/cleanup/v2/live.rs). Other
models keep their usual cleanup profiles.

## Local build

Use Xcode with the Metal toolchain and Rust 1.100.1.

```sh
git submodule update --init native/cohere_metal/cohere-metal
export RUSTUP_TOOLCHAIN=1.100.1
HEX_TEST_BUILD=1 HEX_LOCAL_BUILD=1 scripts/build-app.sh
```

Local builds remain `target/app/Hex Test.app` with updates disabled. The app uses the Swift implementation
through a small C interface. Rust owns the Hex runtime and model selection.
The upstream Swift source is a pinned submodule. Updating it requires
rebuilding both the Swift bridge and its bundled resources.

See [the original Hex documentation](docs/README.md) for general features.

## Development builds

[GitHub Actions](https://github.com/Shandyj/hex-cohere/actions/workflows/cohere-macos.yml)
checks both upstream branches hourly at minute 23 UTC. Use **Run workflow**
on `cohere-dev` for an immediate check. GitHub can delay scheduled jobs.
Unchanged revisions with a published release skip the Mac build.

The default branch `cohere-dev` holds the integration and trusted workflow.
Each candidate merges upstream Hex into that integration and updates the Swift
submodule to a specific commit. The workflow keeps the fork's own workflow
files. The `cohere-tested` branch records source snapshots after successful
build checks. Conflicts or build failures leave the previous release available.
Each [release](https://github.com/Shandyj/hex-cohere/releases) links its inputs.

## Updating the app

Numbered builds check this fork on startup and hourly. The refresh button
checks immediately. The app verifies the Ed25519 signature on
`Hex-Cohere-Metal-arm64.update` against the [public key](src/updater/cohere.pub),
accepts only newer build numbers, then checks the ZIP size, SHA-256, bundle
identity, version and code signature. **Restart to update** applies it,
or quit to install for the next launch. Read-only or renamed copies get a
download link instead. Keep the previous download in case you need to roll back.

The build job has no signing key. A separate publisher checks both downloads
and uses the repository secret `COHERE_UPDATE_ED25519` only to sign the
manifest. `SHA256SUMS` lists both downloads. The feed signature authenticates
updates after the first install and is independent of Apple's notarization.
Local builds and ordinary test builds never use this feed. Set
`HEX_DISABLE_UPDATES=1` at launch to disable it.

The hosted runner checks the bundle identity, signature, architecture, kernels
and unsupported-device fallback. It cannot verify M3+ inference. Run the
[smoke harness](native/cohere_metal/smoke.sh) with local synthetic fixtures
on supported hardware to test transcription. GitHub may disable schedules
on inactive public repositories after 60 days. Re-enable the workflow in
Actions if that happens.
