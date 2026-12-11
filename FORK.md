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
