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
