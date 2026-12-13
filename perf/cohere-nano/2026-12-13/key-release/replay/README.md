# Replaying the Hex key-release experiment

These are local development tools for Apple silicon. They run Hex capture, voice detection, the transcription worker and Cohere Metal Nano in a release test binary. They never open a microphone or paste text. The patches here add test-only instrumentation. Keep them out of the application build.

## Setup

1. Extract this kit into a new folder. Place a clean disposable checkout of the fork in the subfolder `study` at `89c55746b4693888238d737855d345624ce628ea`. The native submodule at `study/native/cohere_metal/cohere-metal` should be at `e7611bee7006809b59dbf3233b163e1f16e95718`. Leave this folder separate from the working app checkout. Each build variant uses a fresh checkout and changes files only in the replay copy.
2. Use the Mac development setup for that Hex revision with Xcode, Rust 1.100.1 and the Cargo fallback runner for `scripts/check`. The build script expects a PATH without optional cargo-nextest. Use a private Python environment with packages from `requirements.txt`. The study used Python 3.13.3.
3. The default model location is the Hex Test models folder. To use another existing installation, set `HEX_BENCH_MODELS` to the directory containing `cohere-metal-nano-q8q4` and `HEX_VAD_MODEL` to the Silero 6.2 F32 GGUF file.
4. Run `bash build.sh key3` in the extracted folder. This builds the final replay binary. The builder formats two unrelated pre-existing Rust files and skips the existing 1,501-line Swift file in a disposable size-check index. It leaves the normal repository and its index alone.
5. For public tests, place the local LibriSpeech dev-clean directory under `data/LibriSpeech/dev-clean`. A symlink works. Public fixture generation and the dev-clean warm-up use those files. Generate controls once with `python code/fixtures.py`. No speech data or model weights are included here.

## Timed comparison

The optional **local** input reads the owner's existing Hex and Hex Test history WAV files and uses matching history timestamps for ordering. Use it only with the owner's permission. The runner deduplicates recordings by content, passes private waveforms and returned text through local pipes, and stores only numeric comparisons and fixed category names. Keep local measurements private. The main study fixed its input set before comparing variants. A new run sees the recordings available when it begins.

The following commands reproduce the main procedure from the kit directory. The live run takes about three times the duration of the retained audio. It replays each method independently at the original speech rate. The focused run accelerates most of the held portion and keeps the pause work and release wait on the clock. Run one timing comparison at a time.

```sh
export HEX_REPLAY_OFFGRID=1 HEX_REPLAY_PACKET_MS=20
python code/key.py chosen local --build key3 --modes raw,full,proof,key --pace focused --seed 250145
python code/key.py live local --build key3 --modes raw,full,proof,key --pace live --seed 423789
python code/evidence.py chosen live
```

- `raw` runs Nano on the complete saved waveform. Use its model duration to measure direct inference.
- `full` waits for standard capture to finish and then makes a single Nano request.
- `proof` uses the installed guarded finish and the existing pause scout.
- `key` starts a guarded draft on key release when eligible. The replay uses the application code and counts starts and reuses.

The default marker is 200 ms before the end of a saved WAV. Use `--offset 40`, `80`, `100`, `300` or `400` to test uncertainty. Use `--policy bt24` for 24 kHz without a stop tone, or `--policy actual` for the 16 kHz input. The default `actual48` reconstructs 48 kHz packets. Set `HEX_REPLAY_PACKET_MS` to 10 or 32 to change packet sizes. Unset `HEX_REPLAY_OFFGRID` to end a packet exactly on release.

Choose a fresh output label for new data, a new build, or new parameters. A repeated label resumes previously completed IDs from `results/`. The evidence script writes aggregate JSON under `analysis/`. Private per-clip counts are excluded from the delivered kit.

## Human transcripts

The bulk runs accelerate capture and synchronize speculative work. Use these results for accuracy only. The clean split has 2,703 public recordings from 40 speakers. The harder test-other split is a separate evaluation and uses the same release policy. To run it, extract test-other.tar.gz from [OpenSLR](https://www.openslr.org/12) into the data directory, alongside dev-clean. The speech data is distributed under CC BY 4.0. The constructed sets reuse public excerpts. Their counts overlap, so report the sets separately.

```sh
export HEX_REPLAY_OFFGRID=1 HEX_REPLAY_PACKET_MS=20
python code/key.py stress3 controls --pace bulk --seed 70409
python code/key.py weak3 weak --pace bulk --seed 80409
python code/key.py clean3 clean --pace bulk --seed 40539
python code/key.py other3 difficult --pace bulk --seed 52838
python code/key.py room3 room --pace bulk --seed 19036 --limit 540 --modes full,proof,key
python code/key.py edge3 edge --pace bulk --seed 98410 --limit 360 --modes full,proof,key
python code/evidence.py stress3 weak3 clean3 other3 room3 edge3
python code/confirm.py
```

The final command replays only those natural public clips that produced a word difference in the accelerated check. It uses original pacing, reads the two results files and reports aggregate agreement in analysis/confirm.json. This is a diagnostic for repeatability. Its selected examples cannot estimate the population error rate.

## Earlier trials

The optional `key1` and `key2` builds reproduce the exploratory comparisons. Compile each in its own fresh kit copy by passing its name to `build.sh`. The initial key1 probe used separate detector sessions. The key2 and key3 runners share one detector and use the same nonblocking release check as Hex.

```sh
unset HEX_REPLAY_OFFGRID
python code/key.py focus1 local --build key1 --pace focused --modes raw,full,proof,key240,key300,key300pad,key120 --seed 610913
python code/key.py stress1 controls --build key1 --pace bulk --modes raw,full,proof,key240,key300,key300pad,key120 --seed 610913
export HEX_REPLAY_OFFGRID=1 HEX_REPLAY_PACKET_MS=20
python code/key.py ring2 local --build key2 --pace focused --modes raw,full,proof,key240,keyring240,keyring300,keyring240pad --seed 250145
python code/key.py stress2 controls --build key2 --pace bulk --modes raw,full,proof,key240,keyring240,keyring300 --seed 70409
```

The numeric suffix denotes milliseconds of observed quiet. The `ring` variants check the latest microphone packets. The `pad` variants add 300 ms of zeros only to the provisional model call. In all runs, a provisional transcript can be used only after the normal guarded decision succeeds. The final version tests the window from 240 ms before the draft cut up through the newest sample. It also skips the draft if the normal early finish is already expected sooner.

## Optional check for changes to numbers and negatives

If the same recordings are still present and the same cutoff is in effect, run `python code/flags.py lead100 lead300 lead400` after the corresponding focused local runs. Each label should use 20 ms packets with the offset event enabled. The script repeats only the previously flagged comparisons and prints aggregate counts. A flag compares normalized digits and a short list of negatives. It does not determine which wording is correct.
