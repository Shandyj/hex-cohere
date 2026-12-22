# Hex-Cohere-Metal

This unofficial Apple Silicon fork offers Stable and Dev builds of Hex with
[Swift cohere-metal](https://github.com/BradleyFarquharson/cohere-metal).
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
- On macOS 26 or later with an Apple M3 or newer, the English picker
  shows **Cohere Transcribe 2**, **Cohere 2 Nano** (the default for new
  English selections) and **Parakeet Unified English**, in that order.
  The two Swift models start their descriptions with **cohere-metal**.
  Changing channels preserves your existing model choice.
- Select the [full 2.15B export](https://huggingface.co/jshandy/cohere-transcribe-2.0-metal-q8q4-head-q8/tree/217405df0ec51b953ad432b275ed40a5d78ddd6e)
  for a larger model (2.16 GB) or the [Nano export](https://huggingface.co/Xylene33/cohere-transcribe-2.0-nano-metal-q8q4/tree/606b4964f50c1a5682b8f0e3280401228a08e19d)
  for a smaller download (486 MB). Both have a q8 encoder. The full
  model keeps its output head at q8 and packs recurrent projections at
  q4. Nano uses a q4 decoder. Parakeet streams while you speak.
- The picker omits a word error comparison when only a single model
  in the Metal group has a figure. The upstream estimate for Unified
  has no recorded dataset or test conditions. Results on one speaker
  do not establish accuracy for other speakers.
- The [installer](src/cohere_metal/bundle.rs) downloads pinned model
  files from Hugging Face on demand. Interrupted downloads resume and
  each size and SHA-256 digest is checked before installation. No account,
  Python, conversion or compiler is needed. Existing local exports under
  `~/.cache/cohere-metal/` take priority, including `full-q8q4-head-q8`,
  `full-q8` and `nano-q8q4`. Stable and Dev share installed models.
- Unsupported machines hide Metal and use the corresponding GGUF size
  for a saved Metal selection. Hex-Cohere-Metal skips CLI symlink installation.
- The engine stays warm during speech. Labs → Dictation → Transcribe in one
  go disables pause-based chunks across models. Long audio still respects the
  35-second limit per Cohere chunk.
- With Cohere Metal selected, enable **Labs → Draft during pauses** and leave
  **Transcribe in one go** off to try guarded finish for hotkey dictation.
  The CLI key is `labs.cohere_pause_draft`. Both channels can prepare a draft
  after 300 ms of quiet in the first ten seconds. At key release, Hex can
  finish after 80 ms of fresh audio when the ending is quiet. It keeps
  listening when it detects an unfinished word.
- **Dev and local test builds** can also start a draft on the same worker
  at key release while checking that ending. Only recordings within one
  35-second window qualify. If speech resumes or verification fails, Hex
  discards the draft. **Stable** skips this extra request.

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
rebuilding both the Swift bridge and its bundled resources. The tokenizer, encoder buffers,
calibration code and Metal kernels come directly from upstream. The build
stages a copy of `Engine.swift` for early weight prefetch and cancellable
drafts. Drafts run the same encoder layers in small batches. Final dictation
uses upstream greedy decoding and the normal single encoder pass.
Always bundle the generated `CohereMetalKernels` directory with its matching
Swift object.

See [the original Hex documentation](docs/README.md) for general features.

## Release channels

**Stable** is the [default download](https://github.com/Shandyj/hex-cohere/releases/latest).
It follows the latest published Hex desktop release and hides developer-only
labs. The 3.9.1 build backports the upstream [idle worker fix](https://github.com/anomalyco/hex/commit/d799f93842a081bb4bfdd41639565fd46511c81d)
and [speech recovery over steady noise](https://github.com/anomalyco/hex/commit/38b50f12f08f5245d22a863f802443af088918dd).

**Dev** prereleases follow Hex dev. Both channels pin the same reviewed
Swift engine so the bridge and bundled Metal kernels stay compatible.
The upstream watcher tracks new Swift changes separately. Both channels use
the same app and data. Choose **General → Update channel**, confirm
**Switch to Stable** or **Switch to Dev** and use **Restart to update**.
A switch can install an earlier build. Allow the app to finish a recording
before restarting. Settings for features missing from an earlier release
may not carry over.

[GitHub Actions](https://github.com/Shandyj/hex-cohere/actions/workflows/cohere-macos.yml)
checks hourly at minute 23 for Dev and 53 for Stable. **Run workflow** on
`cohere-dev` accepts either channel. Both use
`cohere-<channel>-<hex SHA>-<swift SHA>-<fork SHA>` with 12-digit prefixes.
Existing releases skip compilation. Each job applies changes relative to
the fork base `d36b0d6f464b` to the selected Hex revision and restores the
fork’s trusted workflows. Update that base when rebasing the integration.
Successful source snapshots go to `cohere-stable` or `cohere-tested` (Dev).
A conflict, failed build or failed updater test blocks publication.

## Updating the app

Numbered builds check at startup, then hourly on Stable or every ten minutes
on Dev. The refresh button checks immediately. Stable uses GitHub Latest.
The `cohere-dev-feed` branch contains only the signed Dev manifest. Both
check the Ed25519 signature against the [public key](src/updater/cohere.pub)
and the channel in the signed tag, then verify ZIP size, SHA-256, bundle
identity, version and code signature. Same-channel builds must be newer.
Switch confirmation is tied to the offered ZIP. Changing the selection
invalidates a pending update from the other channel. Quit to apply a staged
update at the next launch. Read-only or renamed copies get a download link.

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
