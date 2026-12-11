# Hex with Swift cohere-metal

This unofficial Apple Silicon build follows [Hex dev](https://github.com/anomalyco/hex/tree/dev)
and [cohere-metal main](https://github.com/BradleyFarquharson/cohere-metal).
It compiles the upstream Swift engine and embeds the matching Metal kernels
in **Hex Test.app**. It is independent of the official Hex update service.

## Try it

- Use an Apple M3 or newer with macOS 26 or later for Metal inference.
  On unsupported machines the Metal model is hidden and a saved selection
  falls back to the GGUF Nano runtime.
- Supply a local Nano q8 encoder / q4 decoder export in
  `~/.cache/cohere-metal/nano-q8q4`. The model manager imports it when you
  choose **Cohere Transcribe 2 Nano (cohere-metal, 8-bit)**. The four files
  are verified against the checksums in [bundle.rs](src/cohere_metal/bundle.rs).
  Neither the weights nor any recordings are included in this repository.
- Hex Test uses its own bundle ID (`anomaly.hex.test`), settings, history,
  config and model directories. It does not install a CLI symlink.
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

The result is `target/app/Hex Test.app`. The app uses the Swift implementation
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

Download **Hex-Test-arm64.zip** and **SHA256SUMS** from the same release.
Run `shasum -a 256 -c SHA256SUMS` in the download directory before extracting.
The download is ad-hoc signed and has no Apple notarization. macOS may block
it. Updates are manual. Quit Hex Test and replace only **Hex Test.app**.
Keep your previous copy for rollback. Do not replace the official **Hex.app**.

The hosted runner checks the bundle identity, signature, architecture, kernels
and unsupported-device fallback. It cannot verify M3+ inference. Run the
[smoke harness](native/cohere_metal/smoke.sh) with local synthetic fixtures
on supported hardware to test transcription. GitHub may disable schedules
on inactive public repositories after 60 days. Re-enable the workflow in
Actions if that happens.
