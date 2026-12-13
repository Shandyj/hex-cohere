# Replaying the live preview study

These scripts run locally, without access to a microphone, clipboard, browser or the network. They read saved 16 kHz WAVs under the two Hex profiles and a local copy of LibriSpeech dev-clean. Keep copies of the data private. The driver returns text to the evaluator over an anonymous pipe. Only aggregate counts, quantiles and durations are written to disk. The code does not ship with the app.

## Inputs

- Hex at `89c55746b4693888238d737855d345624ce628ea` with its Metal source pinned at `e7611bee7006809b59dbf3233b163e1f16e95718`, on an M4. Guarded finish makes no native model changes.
- The installed Nano Metal q8q4 folder, or set `HEX_NANO_DIR` to the local folder with weights, index, alignment and vocabulary. Set `LS_DIR` to a complete LibriSpeech dev-clean directory if outside the default cache. The scripts do not need the web app.
- Apple silicon, Xcode, Rust and Python with the packages listed in requirements.txt.

Extract into its own writable directory. Run from the Hex repository root, substituting the path to this kit. Use a Python environment containing the specified packages.

```sh
kit="/path/to/kit"
sh "$kit/build.sh"
python3 "$kit/validate.py"
python3 "$kit/live.py"
python3 "$kit/checks.py" flags personal public
python3 "$kit/display.py"
```

The build script uses the existing Metal compiler inputs, substitutions and striped kernels. A private copy of the build driver adds an executable entry point for reporting elapsed time and word timestamps. No project file is modified. The scripts read current audio, so the selection and counts can change as Hex retains or expires files.

## Output key

Most fields use the array [observations, sum, median, 90th percentile]. Missing times are excluded. Count the sum of indicator fields. `personal.json` groups the replay by duration and by whether the energy policy committed at a pause or forced a split. Only groups with at least eight clips are included. `overall` holds the full-pass reference and the port of Simon Willison's segmenter. Variants marked `hex_` keep the full prefix intact for previews. Other variants summarize the live segmenter. The first number gives the assumed release offset in milliseconds. The second is the stride in 300 ms periods after the first request. A stride of 999 keeps the first request only. The last word distinguishes displaying all normalized words, hiding one word or taking the common prefix of two consecutive drafts. The slower schedules reuse measured request times from the denser run. A real scheduler may change them.

`first` is the estimated time from the beginning of saved audio to an available non-empty normalized preview. `correct_first` is the first preview sharing at least its first word with the final full pass. `before1s` counts clips showing any words one second or more before estimated release. `revised_any` counts clips losing at least one displayed word at some point, including the switch to the full-pass result. `rev_steps` counts such updates before release. Additions alone do not count. Ordered matches use the longest common subsequence. `exact` checks whether the nonempty screen at release matches the complete full-pass words. `cost` adds elapsed native speech recognition time before release, including a request that has started but has yet to finish. It excludes the final full pass. The ratio in the report includes that final pass. Energy consumption, real keyboard latency, paste latency and UI drawing are outside this replay.

`detector.json` records an independent detector check. `gain.json` tests 1×, 8× and 16× sensitivity on the energy detector only. `public.json` uses 5 excerpts per speaker and a repeat of the same 200 clips at reduced volume. The joined set uses separate material from each of the same speakers. `personal-long.json` and `public-long.json` isolate the 20-second split with 2 seconds left open, without energy gating or ongoing drafts. The full speech model runs again on the remainder. Per personal clip, timing fields are medians across three trials and scores must agree. Joined clips get one trial. Post-release computation includes any model time remaining at simulated release. Capture and rendering are excluded. The replay uses each fresh 20.01 s window for an eligible split. In the absence of a timestamped word before the cutoff it retains the entire audio.

The 30 ms ideal frame clock omits the browser, automatic gain control, packetization, worker polling, and the network. The Swift engine uses English clean mode. The original server supports other modes. See [the server](https://github.com/simonw/cohere-transcribe-ui/blob/684652e85f9c5b64f7bfcb99b9b8158511c963f9/server.py#L170-L334) and [the browser](https://github.com/simonw/cohere-transcribe-ui/blob/684652e85f9c5b64f7bfcb99b9b8158511c963f9/index.html#L338-L470).

## Optional gap test

Run `python3 "$kit/boundary.py"` to compare the 20 s word split with an extra requirement for a natural pause. The script tries the same three variants in shuffled order on each recording. It compares the full transcript with the plain rollover and with one that requires a gap of at least 300 ms between two timestamped words. It takes the most recent qualifying midpoint between 12 s and roughly 18 s into the current window. It leaves at least the last 2 s open. If the alignment fails or no gap qualifies, it keeps the audio together. A failed attempt can add work. No prerecorded text is needed for the personal trials. This follow-up normalizes the assembled text once, while the original timing check normalizes the two parts separately.

`boundary.json` stores aggregate results for all eligible personal and constructed clips. In each group, `full` is one complete request, `roll` is the word split and `gap` requires an extra pause. `used` counts clips where a portion was accepted and `diff` counts the ones that differ from one Nano request. `edits` uses the human labels on public material and full Nano on personal audio. `compute` includes every request and `remaining` measures model work left to do at estimated release, including any unfinished earlier call. Each run uses the full final waveform for the last request and abstracts away waiting for the last samples. This estimates recognition work, without taking credit for a shorter capture period.

## Additional speech check

Run `python3 "$kit/followup.py"` after the first gap comparison to rebuild `fresh.json`. This uses 120 more constructed passages, three per speaker. The source clips do not overlap with the 200 short or 40 long examples used earlier in this study. The speakers are shared. The material comes from the same public corpus as the broader Hex study, so it is an internal comparison. Additional silence is 0, 100 or 500 ms. Each gap condition has 40 passages. A paired percentile interval for the change in word error rate uses 10,000 resamples of the 40 speakers with replacement, keeping all passages per speaker. The three values in a delta field give the central estimate and the lower and upper limits in percentage points relative to full Nano.

## Verification

Run `python3 "$kit/audit.py"` to check the supplied aggregate data or a full repeat after all runs complete. Its consistency checks assume the same local input set across runs. Model scheduling and timing may vary. The study used `python3 "$kit/validate.py"` for synthetic frame, cutoff, boundary and revision tests. The other scripts run directly against the locally compiled Metal engine. The build produced the same three shipped kernel source files as the existing release build. These scripts exercise neither the full Hex app nor the Python server from the original project.
