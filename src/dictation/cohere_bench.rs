//! Opt-in release-path benchmark with public 16 kHz mono float PCM only.
use super::*;
use crate::cohere_metal::CohereMetal;
use crate::transcription::engine::{Source, Transcribed};
use crate::transcription::models::{TranscriptionModelId, TranscriptionSelection};
use crate::transcription::{Transcriber, WarmTranscriber, speech_detector};
use std::time::Instant;

#[test]
#[ignore = "needs an isolated HEX_APPLICATION_SUPPORT_DIR, Metal, HEX_VAD_MODEL and HEX_VAD_SPEECH_WAV"]
fn short_pause_release_latency() {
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
        assert!(!clip.is_near_silent());
        let chunks = clip
            .take_pause_chunks()
            .filter(|c| c.reusable_for(&selection, &[], false));
        let selected = selection.clone();
        let result = engine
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
            .unwrap();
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
