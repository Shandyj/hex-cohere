//! Opt-in release-path benchmark with public 16 kHz mono float PCM only.
use super::*;
use crate::cohere_metal::CohereMetal;
use crate::transcription::engine::{Source, Transcribed};
use crate::transcription::models::{TranscriptionModelId, TranscriptionSelection};
use crate::transcription::{Transcriber, WarmTranscriber, speech_detector};
use std::time::Instant;

fn setup() -> (Vec<f32>, TranscriptionSelection, TranscriptionEngine) {
    assert!(std::env::var_os("HEX_APPLICATION_SUPPORT_DIR").is_some());
    let mut wav = hound::WavReader::open(std::env::var("HEX_VAD_SPEECH_WAV").unwrap()).unwrap();
    assert_eq!((wav.spec().sample_rate, wav.spec().channels), (16_000, 1));
    let audio: Vec<_> = wav.samples::<f32>().map(Result::unwrap).collect();
    assert!((16_000..60_000).contains(&audio.len()));
    let selection = TranscriptionSelection {
        model: TranscriptionModelId::CohereTranscribe2NanoMetal,
        language: "en".into(),
    };
    let model = CohereMetal::load(&selection).unwrap();
    let engine =
        TranscriptionEngine::start(WarmTranscriber::serving(Transcriber::CohereMetal(model)))
            .unwrap();
    engine
        .run_and_wait(|_| speech_detector::use_real_for_bench())
        .unwrap();
    speech_detector::use_real_for_bench();

    (audio, selection, engine)
}

fn finish(
    engine: &TranscriptionEngine,
    selection: &TranscriptionSelection,
    mut clip: DictationClip,
) -> Transcribed {
    assert!(!clip.is_near_silent());
    let chunks = clip
        .take_pause_chunks()
        .filter(|c| c.reusable_for(selection, &[], false));
    let selected = selection.clone();
    engine
        .finish_with_chunks(
            None,
            chunks,
            clip.into_transcription_samples(),
            Box::new(move |model, samples| {
                model
                    .activate(&selected)
                    .and_then(|active| active.transcribe_with_language(samples))
                    .map_err(|e| e.to_string())
            }),
        )
        .unwrap()
        .wait()
        .unwrap()
}

#[test]
#[ignore = "needs an isolated HEX_APPLICATION_SUPPORT_DIR, Metal, HEX_VAD_MODEL and HEX_VAD_SPEECH_WAV"]
fn short_pause_release_latency() {
    let (audio, selection, engine) = setup();
    let run = |draft: bool, resumed: bool| -> (Transcribed, f64) {
        let mut samples = vec![0.; 1_600];
        samples.extend_from_slice(&audio);
        samples.resize(samples.len() + 8_000, 0.);
        let mut chunks = engine.begin_pause_chunks().unwrap();
        chunks.enable_drafts(draft, false);
        for end in (320..=samples.len()).step_by(320) {
            chunks.observe(&samples[..end]);
        }
        // The speaker holds the key a little longer after the pause.
        std::thread::sleep(Duration::from_millis(200));
        if draft {
            assert!(chunks.confirmed_speech(samples.len()));
        }
        if resumed {
            samples.extend_from_slice(&audio);
            chunks.observe(&samples);
        }
        let mut clip = DictationClip::for_test(samples);
        clip.pause_chunks = Some(Box::new(chunks));
        let started = Instant::now();
        std::thread::sleep(release_tail::MIN_RELEASE_TAIL);
        clip.tail_samples = 640;
        clip.samples.extend([0.; 640]);
        let result = finish(&engine, &selection, clip);
        (result, started.elapsed().as_secs_f64() * 1000.)
    };
    run(false, false);
    for resumed in [false, true] {
        let (mut normal, mut optimized) = (Vec::new(), Vec::new());
        let mut matches = 0;
        for _ in 0..9 {
            let (reference, before) = run(false, resumed);
            let (actual, after) = run(true, resumed);
            assert!(!reference.text.is_empty());
            assert_eq!(
                actual.source,
                if resumed {
                    Source::Offline
                } else {
                    Source::Chunked
                }
            );
            matches += usize::from(reference.text == actual.text);
            normal.push(before);
            optimized.push(after);
        }
        normal.sort_by(f64::total_cmp);
        optimized.sort_by(f64::total_cmp);
        eprintln!(
            "resumed={resumed} normal_ms={:.2} draft_ms={:.2} exact={matches}/9",
            normal[4], optimized[4]
        );
        if resumed {
            assert_eq!(matches, 9);
        }
    }
}

#[test]
#[ignore = "needs the public short_pause_release_latency fixture and a warm Metal model"]
fn guarded_key_release_latency() {
    use release_tail::cohere::CohereTail;

    let (speech, selection, engine) = setup();
    // Pass the ten-second pause scout limit so we exercise the key-up path.
    // A little steady room noise keeps the standard energy gate open.
    let room: Vec<_> = (0..320)
        .map(|i| if i % 2 == 0 { 0.001 } else { -0.001 })
        .collect();
    let mut prefix = vec![0.; 1_600];
    while prefix.len() < 10 * 16_000 {
        prefix.extend_from_slice(&speech);
    }
    // Re-establish a low noise floor. Otherwise the normal 40 ms finish
    // can win before the 80 ms guard gets to evaluate this fixture.
    prefix.extend([0.; 1_600]);
    for _ in 0..25 {
        prefix.extend_from_slice(&room);
    }
    let start = CaptureInstant::from_nanos(1_000_000_000);
    let at = start + Duration::from_nanos(prefix.len() as u64 * 62_500);
    // Start in voiced audio even if the fixture contains a pause in the middle.
    let peak = speech
        .as_chunks::<1_280>()
        .0
        .iter()
        .enumerate()
        .max_by_key(|(_, block)| {
            let energy = block.iter().map(|x| x * x).sum::<f32>();
            energy.to_bits()
        })
        .unwrap()
        .0;
    let voice = &speech[peak * 1280..];
    let run = |early: bool, resumed: bool| {
        let mut cap = DictationCapture::new(16_000);
        cap.start_hotkey_at(start, Duration::ZERO);
        cap.ingest(&prefix, at);
        assert!(cap.become_intentional(at));
        let mut chunks = engine.begin_pause_chunks().unwrap();
        chunks.enable_drafts(true, false);
        chunks.observe(&prefix);
        cap.recording.as_mut().unwrap().pause_chunks = Some(Box::new(chunks));
        cap.limit_stream_to(at, POST_RELEASE_TAIL);
        let started = Instant::now();
        let mut guard = if early {
            CohereTail::begin(&mut cap, at)
        } else {
            CohereTail::default()
        };
        let mut elapsed = Duration::ZERO;
        let tail = loop {
            if let ReleaseTail::Through(tail) = guard.next(&mut cap, at, Duration::ZERO) {
                break tail;
            }
            let offset = samples_for(elapsed, 16_000);
            elapsed += Duration::from_millis(20);
            assert!(elapsed <= MAX_RELEASE_TAIL);
            std::thread::sleep(elapsed.saturating_sub(started.elapsed()));
            let audio = if resumed && offset + 320 <= voice.len() {
                &voice[offset..offset + 320]
            } else {
                &room
            };
            cap.ingest(audio, at + elapsed);
        };
        let Finish::Transcribe(clip) = cap.finish_with_tail(at, tail) else {
            panic!("expected dictation")
        };
        let result = finish(&engine, &selection, clip);
        (result, started.elapsed().as_secs_f64() * 1000., tail)
    };
    run(false, false);
    for resumed in [false, true] {
        let mut times = [Vec::new(), Vec::new()];
        let mut matches = 0;
        for _ in 0..5 {
            let (reference, before, tail) = run(false, resumed);
            let (actual, after, kept) = run(true, resumed);
            assert_eq!(kept, tail);
            if !resumed {
                assert_eq!(kept, Duration::from_millis(80));
            }
            assert_eq!(reference.source, Source::Offline);
            assert!(!reference.text.is_empty());
            assert_eq!(
                actual.source,
                if resumed {
                    Source::Offline
                } else {
                    Source::Chunked
                }
            );
            matches += usize::from(reference.text == actual.text);
            times[0].push(before);
            times[1].push(after);
        }
        for group in &mut times {
            group.sort_by(f64::total_cmp);
        }
        eprintln!(
            "resumed={resumed} guard_ms={:.2} key_ms={:.2} exact={matches}/5",
            times[0][2], times[1][2]
        );
        if resumed {
            assert_eq!(matches, 5);
        }
    }
}

fn read_wav_16k_mono(path: &std::path::Path) -> Vec<f32> {
    let mut reader = hound::WavReader::open(path)
        .unwrap_or_else(|error| panic!("open WAV {}: {error}", path.display()));
    let spec = reader.spec();
    assert_eq!(spec.channels, 1, "expected mono WAV: {}", path.display());
    assert_eq!(
        spec.sample_rate,
        16_000,
        "expected 16 kHz WAV: {}",
        path.display()
    );
    match spec.sample_format {
        hound::SampleFormat::Float => reader
            .samples::<f32>()
            .map(|sample| sample.expect("read f32 sample"))
            .collect(),
        hound::SampleFormat::Int => {
            let scale = (1_i64 << (spec.bits_per_sample - 1)) as f32;
            reader
                .samples::<i32>()
                .map(|sample| sample.expect("read int sample") as f32 / scale)
                .collect()
        }
    }
}

/// Full-pipeline comparison benchmark for a single model (`HEX_BENCH_MODEL`),
/// intended to be invoked once per model in separate processes so two models
/// are never loaded simultaneously.
///
/// Exercises real Silero VAD, `PauseChunks` + `cohere_pause_draft`, real
/// `CohereMetal` inference, vocabulary corrections, and `DictationProcessor`
/// (`AppSettings` loaded from `HEX_APPLICATION_SUPPORT_DIR`).
#[test]
#[ignore = "needs isolated HEX_APPLICATION_SUPPORT_DIR, HEX_BENCH_MODEL, HEX_BENCH_CLIPS, HEX_VAD_MODEL"]
fn full_pipeline_suite() {
    use crate::app_settings::AppSettings;
    use crate::dictation::context::ContextSnapshot;
    use crate::dictation::processor::{Profiles, Source as ProcSource};
    use std::io::Write;
    use std::sync::atomic::AtomicBool;

    assert!(
        std::env::var_os("HEX_APPLICATION_SUPPORT_DIR").is_some(),
        "set HEX_APPLICATION_SUPPORT_DIR so user Hex data is untouched"
    );
    let model_id: TranscriptionModelId = std::env::var("HEX_BENCH_MODEL")
        .expect("set HEX_BENCH_MODEL")
        .trim()
        .parse()
        .expect("valid TranscriptionModelId");
    let wavs = std::env::var_os("HEX_BENCH_CLIPS")
        .expect("set HEX_BENCH_CLIPS to colon-separated 16 kHz mono WAVs");
    let out_path = std::env::var_os("HEX_BENCH_OUT");

    let settings = AppSettings::load().unwrap_or_default();
    settings.apply_runtime();
    let profiles = Profiles::from_settings(&settings.dictation_processing);

    let selection = TranscriptionSelection {
        model: model_id,
        language: "en".into(),
    };
    let load_started = Instant::now();
    let model = CohereMetal::load(&selection)
        .unwrap_or_else(|err| panic!("load {}: {err:#}", model_id.as_str()));
    let load_ms = load_started.elapsed().as_secs_f64() * 1000.0;
    let engine =
        TranscriptionEngine::start(WarmTranscriber::serving(Transcriber::CohereMetal(model)))
            .unwrap();
    engine
        .run_and_wait(|_| speech_detector::use_real_for_bench())
        .unwrap();
    speech_detector::use_real_for_bench();

    let clips: Vec<_> = std::env::split_paths(&wavs)
        .map(|path| {
            let samples = read_wav_16k_mono(&path);
            (path, samples)
        })
        .collect();
    assert!(!clips.is_empty(), "HEX_BENCH_CLIPS is empty");

    // Two untimed warm-up passes so Metal pipelines and GPU clocks are steady.
    for _ in 0..2 {
        let warm_samples = clips[0].1.clone();
        let selected = selection.clone();
        let _ = engine
            .finish_with_chunks(
                None,
                None,
                warm_samples,
                Box::new(move |model, samples| {
                    model
                        .activate(&selected)
                        .and_then(|active| active.transcribe_with_language(samples))
                        .map_err(|e| e.to_string())
                }),
            )
            .unwrap()
            .wait()
            .unwrap();
    }

    let cancelled = AtomicBool::new(false);
    let context = ContextSnapshot {
        transcription_model: Some(model_id),
        ..Default::default()
    };

    eprintln!(
        "=== {} (load {:.1} ms, {} clips) ===",
        model_id.as_str(),
        load_ms,
        clips.len()
    );

    for (path, samples) in &clips {
        let audio_ms = samples.len() as f64 / 16.0;

        // 1) Whole-clip offline pass (pause chunking off).
        let whole_started = Instant::now();
        let selected = selection.clone();
        let whole_result = engine
            .finish_with_chunks(
                None,
                None,
                samples.clone(),
                Box::new(move |model, samples| {
                    model
                        .activate(&selected)
                        .and_then(|active| active.transcribe_with_language(samples))
                        .map_err(|e| e.to_string())
                }),
            )
            .unwrap()
            .wait()
            .unwrap();
        let whole_ms = whole_started.elapsed().as_secs_f64() * 1000.0;

        let run_pause_mode = |enable_drafts: bool| -> (Transcribed, f64, usize, f64) {
            let mut chunks = engine.begin_pause_chunks().unwrap();
            chunks.enable_drafts(enable_drafts, false);
            let mut prev_submitted = 0usize;
            let mut draft_started_at: Option<usize> = None;
            for end in (320..=samples.len()).step_by(320) {
                chunks.observe(&samples[..end]);
                let submitted = chunks.submitted_chunks();
                if submitted > prev_submitted {
                    prev_submitted = submitted;
                    let remaining_ms = samples.len().saturating_sub(end) / 16;
                    // Wait up to the actual remaining audio time after this pause
                    // for the background chunk to finish, without touching the
                    // engine's chunk_cache.
                    let deadline = Instant::now() + Duration::from_millis(remaining_ms as u64);
                    while chunks.in_flight_chunks() > 0 && Instant::now() < deadline {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                } else if enable_drafts
                    && draft_started_at.is_none()
                    && chunks.confirmed_speech(end)
                {
                    draft_started_at = Some(end);
                }
            }
            if !samples.len().is_multiple_of(320) {
                chunks.observe(samples);
            }
            if let Some(started_sample) = draft_started_at {
                let tail_ms = samples.len().saturating_sub(started_sample) / 16;
                let deadline = Instant::now() + Duration::from_millis((tail_ms as u64).min(1_000));
                while chunks.in_flight_chunks() > 0 && Instant::now() < deadline {
                    std::thread::sleep(Duration::from_millis(5));
                }
            }
            let submitted_chunks = chunks.submitted_chunks();
            let sealed_end_ms = chunks.sealed_end() as f64 / 16.0;
            let mut clip = DictationClip::for_test(samples.clone());
            clip.pause_chunks = Some(Box::new(chunks));
            let pipe_started = Instant::now();
            let pipe_result = finish(&engine, &selection, clip);
            let pipeline_ms = pipe_started.elapsed().as_secs_f64() * 1000.0;
            (pipe_result, pipeline_ms, submitted_chunks, sealed_end_ms)
        };

        // 2) Standard pause chunking (drafts off).
        let (chunk_result, chunked_ms, chunk_count, chunk_sealed_ms) = run_pause_mode(false);

        // 3) Pause chunking + cohere_pause_draft (matches hex-test settings).
        let (pipe_result, pipeline_ms, submitted_chunks, sealed_end_ms) = run_pause_mode(true);

        // 4) Run Hex's DictationProcessor (vocabulary, spoken formatting,
        // spoken symbols, fillers, tech terms, polished style).
        let proc_started = Instant::now();
        let processed = profiles.process_cancellable(
            &pipe_result.text,
            "en",
            &context,
            &cancelled,
            ProcSource::Dictation,
        );
        let process_ms = proc_started.elapsed().as_secs_f64() * 1000.0;

        let whole_processed = profiles.process_cancellable(
            &whole_result.text,
            "en",
            &context,
            &cancelled,
            ProcSource::Dictation,
        );
        let chunk_processed = profiles.process_cancellable(
            &chunk_result.text,
            "en",
            &context,
            &cancelled,
            ProcSource::Dictation,
        );

        let src_name = |s: &Source| match s {
            Source::Chunked => "chunked",
            Source::Offline => "offline",
            Source::Stream => "stream",
            Source::Fallback(_) => "fallback",
        };
        let source_str = src_name(&pipe_result.source);
        let chunk_source_str = src_name(&chunk_result.source);
        let clip_name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned();
        eprintln!(
            "{} | {} ({:.1}s) | whole {:.1}ms | pause {:.1}ms ({}, c={}) | draft {:.1}ms ({}, c={}) | proc {:.1}ms",
            model_id.as_str(),
            clip_name,
            audio_ms / 1000.0,
            whole_ms,
            chunked_ms,
            chunk_source_str,
            chunk_count,
            pipeline_ms,
            source_str,
            submitted_chunks,
            process_ms
        );

        if let Some(out) = &out_path {
            let line = serde_json::json!({
                "model": model_id.as_str(),
                "load_ms": load_ms,
                "clip": clip_name,
                "audio_ms": audio_ms,
                "whole_ms": whole_ms,
                "chunked_ms": chunked_ms,
                "chunk_source": chunk_source_str,
                "chunk_count": chunk_count,
                "chunk_sealed_ms": chunk_sealed_ms,
                "pipeline_ms": pipeline_ms,
                "process_ms": process_ms,
                "source": source_str,
                "submitted_chunks": submitted_chunks,
                "sealed_end_ms": sealed_end_ms,
                "whole_raw": whole_result.text,
                "whole_processed": whole_processed.text,
                "chunk_raw": chunk_result.text,
                "chunk_processed": chunk_processed.text,
                "pipeline_raw": pipe_result.text,
                "pipeline_processed": processed.text,
            });
            let mut file = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(out)
                .expect("open HEX_BENCH_OUT");
            writeln!(file, "{line}").expect("write HEX_BENCH_OUT");
        }
    }
    drop(engine);
    assert!(
        !crate::cohere_metal::is_loaded(),
        "cohere-metal engine must unload cleanly"
    );
}
