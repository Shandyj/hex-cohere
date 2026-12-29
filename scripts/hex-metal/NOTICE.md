## Hex Metal for Apple Silicon

Hex Metal includes the [cohere-metal](https://github.com/BradleyFarquharson/cohere-metal/tree/7751b76f18fb2db27aea3417a72740ee1e74e704)
Swift engine with local prefetch and cancellation changes, a Swift bridge and
four matching Metal kernels. See `Licenses/CohereMetal-LICENSE` for Bradley
Farquharson’s MIT licence. The Full and Nano transcription packs are separate
downloads and retain their own model terms.

The only bundled model is the Silero Team’s speech detector
`silero-vad-v6.2-F32.gguf`. See `Licenses/LICENSE.silero_vad` for the MIT
licence covering the detector and its runtime. The
[GGUF conversion](https://huggingface.co/handy-computer/silero-vad-v6.2-gguf/tree/a9b2d61c20ae4ddf3644edb34969e8185a485448)
by handy-computer repackaged [Silero VAD](https://github.com/snakers4/silero-vad/tree/5cd7945)
for [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp).
It changed tensor names and layout while retaining the original trained weights.
See the [conversion notice](https://huggingface.co/handy-computer/silero-vad-v6.2-gguf/blob/a9b2d61c20ae4ddf3644edb34969e8185a485448/NOTICE).

Blood 0.0.26 terms and notices accompany the app in `Licenses/Blood-LICENSE`,
`Licenses/Blood-THIRD-PARTY-NOTICES.md` and `Licenses/Blood-UNICODE-LICENSE.txt`.
