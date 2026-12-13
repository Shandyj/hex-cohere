# Hex Nano replay kit

This is a local research harness for Apple silicon. It does not install, launch, or update the desktop app. Keep it separate from the small application patch supplied alongside the report. The instrumentation patch contains test-only switches and should never ship.

## Reproduce a local comparison

1. Unpack to a new directory owned by you. Put a clean, disposable copy of the fork at `study/` inside this directory. Use revision `89c55746b4693888238d737855d345624ce628ea` and the Cohere Metal submodule at `e7611bee7006809b59dbf3233b163e1f16e95718`. Run all commands from the kit root. The builder changes files inside this disposable copy.
2. Use the Mac development environment for that Hex revision, including Xcode, the model files already installed by Hex, Rust 1.100.1 and Python. The exact Python and library versions tested are in `platform.json` and `requirements.txt`. Run in a private virtual environment. The reference build used the fallback runner in `scripts/check`, with cargo-nextest absent from PATH.
3. Install the Python dependencies and compile the harness. The default models directory is the standard Hex support directory. If needed, set `HEX_BENCH_MODELS` to a local directory containing the pinned `cohere-metal-nano-q8q4` model, and `HEX_VAD_MODEL` to the Silero 6.2 F32 GGUF. The builder runs the Hex check script with a release binary, ignores no test failures, and isolates existing formatting and iOS size issues in the disposable copy.
4. Run the local command only on a Mac whose owner has approved use of the saved history. The local path reads the Hex and Hex Test history WAVs, deduplicates them by file content and reads matching history in memory. No personal transcript, audio, path, or digest goes into the result rows. Do not share individual results or logs without reviewing them.

```sh
python -m pip install -r requirements.txt
bash build.sh
python code/replay.py local-focus local --build bench9 --modes full,off,now,A,B,C,Cpad,proof,proof18,proof380 --policy actual --pace focused --seed 437278
python code/stats.py local-focus
python code/replay.py local-live local --build bench9 --modes full,off,proof --policy actual48 --pace live --seed 629403
python code/stats.py local-live
```

Use a fresh label for a change of parameters or inputs. Reusing a label resumes based on completed case IDs. Recordings are enumerated in chronological order. The original Mac had 162 unique files. An evolving history changes this count and the associated IDs.

The warm-up uses LibriSpeech dev-clean 2803-154328-0013 when available. The standalone kit falls back to a synthetic tone entirely in memory when the public corpus is absent. This changes only warm-up. The recorded benchmarks used the real dev-clean warm-up.

## Read the measurements

- `off` runs the stock dictation path and `now` enables its existing 380 ms draft. Both use the checked-out fork at the base revision.
- `full` calls the warm Nano model on the complete audio that the standard capture policy would have delivered. It bypasses the final silence rejection. In an adaptive run, `raw` additionally submits the entire original 16 kHz recording in one call. On generated stress cases, `raw` includes 600 ms after the simulated release. Nano handles long inputs internally.
- `A` uses 300 ms and a two-frame speech safeguard. `B` also delays permanent chunks to 10 s and tests a sensitive release extension. `C` tests the Suniye-style whole-prefix method with Hex's own detector. `Cpad` adds a second of silence to that provisional decode.
- `proof` tests the guarded 80 ms finish with full context through 35 s. `proof18` tests an 18 s threshold. `proof380` keeps the previous draft timing. All three use recent speech evidence for a possible extension, and require the post-draft audio to pass both speech checks.
- `--pace bulk` accelerates delivery. Compare words, invocation counts and measured native call time only. `focused` accelerates inactive recording time and runs relevant waits in real time. `live` uses wall-clock 20 ms audio packets and the hold ticker. No mode plays audio, opens the microphone, pastes, or sends text to another process outside the local harness.
- `--policy fixed` supplies the same audio across the baseline and proposal arms. An experimental early-exit arm may end earlier. `adaptive` uses Hex's release policy with no tone. `actual` applies the Classic tone allowance without playback. `actual48` additionally feeds a 48 kHz reconstruction so the Hex resampler runs. This reconstruction cannot recover detail from the original microphone. The saved files are 16 kHz.
- The default release estimate is 200 ms before the end of each saved file. Set `--offset 40` or `--offset 400` for sensitivity checks. If the requested tail extends past the file, added samples are zeros. There is no evidence of what the person said after the file ended.
- Timing fields are milliseconds. `wait_ms` ends at the recognition result. `model_ms` sums measured native call durations including discarded work. It is distinct from GPU utilization, energy and total release time. `asr_calls` counts native calls, excluding warm pulses. `vs`, `off`, `raw` and `ref` store arrays of reference word count, substitutions, deletions, insertions, last-word mismatch, and first-word mismatch. Local `ref` denotes a machine transcript. Only the public sets support human-reference WER.

## Public evaluation

No model, audio, or reference transcripts are bundled. Obtain the licensed datasets independently. The loader reads local files and checks all selected IDs and reference checksums against `public-index.csv`. A partial download can be used for local history warm-up. Rebuilding the complete public evaluation needs all listed splits.

- Put the extracted [LibriSpeech](https://www.openslr.org/12/) dev-clean, test-clean and test-other folders in `data/LibriSpeech/`.
- Put the test parquet shards from [the pinned ESB release](https://huggingface.co/datasets/hf-audio/esb-datasets-test-only-sorted/tree/de79e57adf9983993bcc72586d7313460825f5eb) under `data/ami/`, `data/gigaspeech/`, `data/earnings22/` and `data/voxpopuli/` with their original names.
- Put the test parquet shards from [FLEURS](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd) under `data/en_us/`.

```sh
python code/prepare_public.py
python code/verify_data.py
python code/fixtures.py
python code/scenarios.py
python code/natural.py
python code/replay.py public public --build bench9 --policy fixed --seed 182597 --modes full,off,now,A,B,C,Cpad,proof,proof18,proof380
python code/replay.py recontrol controlled --policy adaptive --seed 9231 --build bench9 --modes full,off,now,A,B,C,Cpad,proof,proof18
python code/scenarios.py multi multi bench9 bulk full,off,now,A,B,C,Cpad,proof,proof18,proof10,proof380
python code/scenarios.py natural endings bench9 bulk full,off,proof,proof18 tone
python code/scenarios.py late restarts bench9 bulk full,off,proof,proof18 tone
python code/scenarios.py noise noaudio bench9 bulk full,off,proof tone
python code/scenarios.py tap tones bench9 bulk full,off,proof tone
python code/post_release.py post bench9 full,off,proof
python code/assess.py recontrol multi endings restarts noaudio tones post
python code/rate_stress.py bench9
python code/analytics.py public
python code/risk.py
python code/location.py
python code/short_sensitivity.py bench9 proof
python code/overlap.py controls bench9
python code/overlap.py public bench9
```

Generated fixtures reuse public clips. Keep their outcomes separate from the public corpus. Exclude the 200 overlapping `LS other concat` cases from the primary human-reference score. For every group sum substitutions, deletions and insertions across cases, then divide by total reference words. A silence-gated blank thus counts against the pipeline whenever the reference contains words. Report direct model performance separately.


## Timing and exploratory runs

The initial comparison of all proposals used 16 kHz recordings in focused mode. The main comparison used real-time 48 kHz input delivered in memory. The updated microphone-buffer version was checked for the same decisions at 16 kHz, then measured at 48 kHz with real-time delivery. The worked examples below require the same profile to stay unchanged between passes. The aggregate reporting script for personal recordings expects the original sample count. Use the general stats script with a new label on a different collection. The controls and 24 kHz stress command need generated public fixtures. Run the examples involving personal recordings only with the owner’s permission.

```sh
export D="$PWD" PY="$(command -v python)"
bash code/rate_sensitivity9.sh
python code/sensor24.py
python code/overlap.py local bench9
python code/recent_live.py bench9
python code/replay.py local-early local --build bench9 --policy actual --offset 400 --seed 91215 --modes full,off,now,A,B,C,proof,proof18
python code/replay.py local-late local --build bench9 --policy actual --offset 40 --seed 81112 --modes full,off,now,A,B,C,proof,proof18
python code/replay.py local-same local --build bench9 --policy fixed --seed 1706 --modes full,off,now,A,B,C,Cpad,proof,proof18
python code/scenarios.py multi multi-focus bench9 focused full,off,now,A,B,C,Cpad,proof,proof18
python code/meter.py bench9 3 full,off,now,A,B,C,Cpad,proof main
python code/meter.py bench9 3 full,off,proof input48 actual48
bash code/gate.sh
python code/probe_words.py
python code/key_up.py local
```

The public-only probe_words command tests 168 isolated words and 96 non-speech examples without using the local history. It requires the public datasets and generated challenges. The last command uses a separate detector probe and asks how often the model output would differ if a whole-prefix decode started when the key was released. Its model calls use real inference. It does not measure concurrent execution or a real latency saving. It relies on the local-focus, multi, endings, restarts and tones runs described above.

## Key-up experiment and packet controls

The overlap commands above exercise a separate Rust prototype inside the timed harness. They use Hex’s serial engine and its actual resampler output. The `proofKey` arm starts a provisional request at release, `proofKeyPad` zero-fills from the last available model sample to the expected 80 ms ending and `proofKey40Pad` waits 40 ms before doing the same. The result can only be used after the quiet check passes. The public subset includes all early-exit cases in the fixed-input evaluation. The script checks that the repeated whole-pass and guarded outputs agree with the preceding public run. This experiment is absent from the application patch.

The recent_live command runs a second real-time comparison on the newest 40 local recordings after the main local-live run. Its two timed arms are the guarded build and the unpadded key-up prototype. The whole-pass controls are accelerated and serve as agreement references alone. Keep the same history for both commands.

The 24 kHz script also invokes the packet comparison. In this consolidated harness, `proof` checks all audio delivered in the last packet but keeps exactly 80 ms when the early exit succeeds. `proofPacket` reproduces the previous whole-packet control. The timing and public runs used 20 ms packets, which are aligned at this threshold. The `local-ring-32` row in the original study predated the fixed cutoff. Use the `proofPacket` arm in `local-aligned-32` to see that control. The offset variants vary the first post-release packet according to the position of the key release within the nominal buffer.

The replay kit combines the final test hooks into one test binary. Several studies used earlier binaries with the same active behavior for their 20 ms inputs. Use the pinned releases and exact audio selection for closest reproducibility. Timing changes with load and thermal conditions. The aggregate reports and checksum manifest cover the supplied run.

## Waiting for a quiet final syllable

For the public-only extension experiment, first finish the `recontrol`, `endings` and `restarts` runs. Run these commands from the kit root.

```sh
export D="$PWD"
bash code/compile_tail.sh
python code/extend_test.py run
python code/extend_test.py evaluate
```

The summary prints one line for each proposed early cutoff. Each entry gives the number of recordings stopped at that cutoff, total word edits, incorrect final words and newly lost endings compared to a 600 ms wait. The first entry always stops at the shorter length. The third entry is the trial that requires the four most recent speech scores to stay below 0.4. These are preselected cases where a quiet ending had already prompted an extension, so do not generalize the saving to all dictations.
