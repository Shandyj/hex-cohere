# Hex Nano performance experiments

This archive records the experiments behind the guarded finish and the Dev key-release trial for Cohere Transcribe 2 Nano Metal, 8-bit, on Apple M4. The source for both channels is [6c8e5c770](https://github.com/Shandyj/hex-cohere/commit/6c8e5c770d0369bad22c31ad2ccd4aa363774a51). The application builds do not depend on this archive.

Both paths use **Labs → Draft during pauses** with **Transcribe in one go** off. On Stable, a quiet ending can finish after 80 ms of fresh audio. On Dev, one provisional Nano call may run during the same check. If the ending is uncertain, Hex keeps listening and uses its ordinary fallback.

## What the measurements cover

| Directory | Experiment |
| --- | --- |
| [profiles](profiles) | Startup, CPU and GPU work, memory reuse, compact weights, ANE, FluidAudio, speculative token verification and live display |
| [gguf-vs-metal](gguf-vs-metal) | Earlier partial comparison of the Hex GGUF path, plain GGUF and Metal. The three columns use g, c and m respectively. |
| [ane-opt](ane-opt) and [ane-opt3](ane-opt3) | Alternative encoder configurations and startup |
| [accuracy](accuracy) | Backend accuracy summaries by dataset, duration and bucket |
| [pipeline](pipeline) | Detector early exit and pause draft behavior. The detector also had zero disagreements across 1,440 variations. |
| [pause](pause) | Pause thresholds, one-shot drafting, resume and skip policies on constructed public audio |
| [guarded](guarded) | Earlier drafts (A), delayed splitting (B), full-prefix drafts (C), padding and guarded finish |
| [live-preview](live-preview) | Display revisions, gain sensitivity and segmentation. See the [aggregate tables](profiles/live-preview.md). |
| [key-release](key-release) | Provisional decoding during the release guard, packet sizes, timing assumptions, noise and weak endings |

## Interpreting the comparisons

Use paired results from the same replay. The 162-recording guarded study paced the full capture. The subsequent 163-recording comparison accelerated earlier speech and timed the finish and inference. Release was estimated 200 ms before the end of a retained WAV in the principal comparison. It did not measure UI or paste latency.

| Timed finish on 163 recordings | Median ms | P90 ms | Mean ms | Below 100 ms | Same normalized words as complete-file Nano |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full Nano with standard capture | 284.7 | 335.7 | 292.0 | 0 | 159 |
| Guarded finish | 205.7 | 325.5 | 224.5 | 0 | 157 |
| Key-release draft | 133.4 | 319.4 | 188.9 | 43 | 158 |

The median of the per-recording savings was 31.7 ms. The difference between the two medians was 72.2 ms. The draft ran 113 times and was used 85 times. Total model calls rose from 184 to 213. On 162 of 163 recordings the two methods produced the same normalized words. The remaining result matched a complete-file Nano pass with the draft. There are no independent human labels for those recordings.

The [input variations](key-release/Timing.csv) include other release estimates and sample rates. Some changed numbers, negatives or an ending. The 40 ms estimate ran out of real audio before the 80 ms check. The final test stopped before the 16 kHz comparison, additional test-other run and fully paced key-release study were complete. Those results are excluded.

On [LibriSpeech dev-clean](https://www.openslr.org/12), the guard made 996 word errors and the release draft made 999 across 54,798 reference words. Four constructed stress sets gave identical normalized words between the two policies. Both missed 128 of 216 deliberately late or faint final words. An unconstrained complete-file request missed 68. Keep those checks separate from natural speech accuracy.

## Replaying a study

Use the historical base described in each replay directory, in a disposable checkout. The staged application patches preserve the exact trial revisions. Apply the guarded patch before the key-release-only patch if reconstructing the experimental apps from 89c55746b. Released source adds the channel gate and compatibility with upstream changes.

- [Guarded replay instructions](guarded/replay/README.md) cover the 17,492 natural public clips and 200 concatenations. The public result archive keys refer to [this index](guarded/replay/public-index.csv).
- [Key-release replay instructions](key-release/replay/README.md) include the three prototype builds. The commands also describe optional checks beyond the completed data. The final runner is key3. In its tables, proof means guarded finish, key means the release draft and raw means complete-file Nano.
- [Live preview instructions](live-preview/replay/REPLAY.md) describe the separate Swift runner. Recreate any local intermediate files on the test machine.
- The early pause harness uses the same 89c55746b base. Generate the public fixtures with the supplied Python script and use the experiment patch only in a disposable checkout.

Private recordings are represented only by aggregates. There are no model weights, recorded audio, personal transcripts, local logs or per-recording private data in this branch. Obtain the source datasets and model separately. Verify this folder with `shasum -a 256 -c SHA256SUMS`.
