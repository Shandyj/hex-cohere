use super::*;
use crate::cohere_metal::CohereMetal;
use crate::transcription::engine::TranscriptionEngine;
use crate::transcription::models::{TranscriptionModelId, TranscriptionSelection};
use crate::transcription::{Transcriber, WarmTranscriber};

fn sound(rate: u32, ms: usize, amplitude: f32) -> Vec<f32> {
    (0..rate as usize * ms / 1000)
        .map(|i| amplitude * (std::f32::consts::TAU * 200. * i as f32 / rate as f32).sin())
        .collect()
}

fn recording(rate: u32, enabled: bool, whole: bool) -> (DictationCapture, CaptureInstant) {
    let selection = TranscriptionSelection {
        model: TranscriptionModelId::CohereTranscribe2NanoMetal,
        language: "en".into(),
    };
    let engine = TranscriptionEngine::start(WarmTranscriber::serving(Transcriber::CohereMetal(
        CohereMetal::for_test(&selection.language),
    )))
    .unwrap();
    let mut chunks = engine.begin_pause_chunks().unwrap();
    chunks.enable_drafts(enabled, whole);
    let mut capture = DictationCapture::new(rate);
    let start = CaptureInstant::from_nanos(1_000_000_000);
    let at = start + Duration::from_secs(1);
    capture.start_hotkey_at(start, Duration::ZERO);
    let mut x = sound(rate, 100, 0.);
    x.extend(sound(rate, 500, 0.12));
    x.extend(sound(rate, 400, 0.001));
    capture.ingest(&x, at);
    assert!(capture.become_intentional(at));
    capture.recording.as_mut().unwrap().pause_chunks = Some(Box::new(chunks));
    capture.limit_stream_to(at, POST_RELEASE_TAIL);
    (capture, at)
}

#[test]
fn checks_fresh_quiet_without_waiting_for_a_full_resampler_block() {
    let _silent = speech_detector::override_for_test(Some(false));
    for rate in [16000, 24000, 44100, 48000, 96000] {
        let (mut cap, at) = recording(rate, true, false);
        let mut policy = CohereTail::default();
        let mut decided = None;
        for ms in (20..=200).step_by(20) {
            cap.ingest(&sound(rate, 20, 0.001), at + Duration::from_millis(ms));
            if let ReleaseTail::Through(t) = policy.next(&cap, at, Duration::ZERO) {
                assert_eq!(t, Duration::from_millis(ms));
                decided = Some(t);
                break;
            }
        }
        let t = decided.expect("a decision by 200 ms");
        assert_eq!(t, FRESH, "{rate} Hz");
        let crate::dictation::Finish::Transcribe(clip) = cap.finish_with_tail(at, t) else {
            panic!("expected dictation")
        };
        assert_eq!(clip.tail_samples, samples_for(t, PARAKEET_SAMPLE_RATE));
    }
}

#[test]
fn disabled_whole_missing_detector_and_gaps_keep_the_original_wait() {
    for (enabled, whole, gap, verdict) in [
        (false, false, false, Some(false)),
        (true, true, false, Some(false)),
        (true, false, true, Some(false)),
        (true, false, false, None),
    ] {
        let _detector = speech_detector::override_for_test(verdict);
        let (mut cap, at) = recording(16000, enabled, whole);
        cap.ingest(&sound(16000, 120, 0.001), at + Duration::from_millis(120));
        if gap {
            cap.recording.as_mut().unwrap().max_chunk_gap =
                CHUNK_GAP_TOLERANCE + Duration::from_millis(1);
        }
        let original = cap.release_tail(at, Duration::ZERO);
        assert_eq!(original, ReleaseTail::Waiting { growing: false });
        assert_eq!(
            CohereTail::default().next(&cap, at, Duration::ZERO),
            original
        );
    }
}

#[test]
fn an_energy_rise_or_nonfinite_partial_frame_cannot_end_capture() {
    let _silent = speech_detector::override_for_test(Some(false));
    let mut x = sound(16000, 320, 0.001);
    assert!(steady_room(&x));
    assert!(!steady_room(&x[..FRAME_SAMPLES - 1]));
    x[FRAME_SAMPLES..2 * FRAME_SAMPLES].fill(0.);
    assert!(!steady_room(&x));
    let mut x = sound(16000, 320, 0.001);
    x.push(0.1);
    assert!(!steady_room(&x));
    *x.last_mut().unwrap() = f32::NAN;
    assert!(!steady_room(&x));
}

#[test]
fn suspected_quiet_speech_gets_a_bounded_extension() {
    let _speech = speech_detector::override_for_test(Some(true));
    let (mut cap, at) = recording(16000, true, false);
    let mut policy = CohereTail::default();
    for ms in (20..=600).step_by(20) {
        cap.ingest(&sound(16000, 20, 0.001), at + Duration::from_millis(ms));
        let decision = policy.next(&cap, at, Duration::ZERO);
        if ms < 200 {
            assert_eq!(decision, ReleaseTail::Waiting { growing: false })
        } else if ms < 600 {
            assert_eq!(decision, ReleaseTail::Waiting { growing: true })
        } else {
            assert_eq!(decision, ReleaseTail::Through(MAX_RELEASE_TAIL))
        }
    }
}

#[test]
fn an_off_grid_release_keeps_the_same_quiet_tail_regardless_of_packet_size() {
    let _silent = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(16000, true, false);
    let at = at + Duration::from_nanos(37_072);
    let mut policy = CohereTail::default();
    let quiet = sound(16000, 101, 0.001);
    let one_short = samples_for(FRESH, PARAKEET_SAMPLE_RATE);
    cap.ingest(
        &quiet[..one_short],
        at + Duration::from_nanos((one_short as u64) * 62_500 - 37_072),
    );
    assert_eq!(
        policy.next(&cap, at, Duration::ZERO),
        ReleaseTail::Waiting { growing: false }
    );
    cap.ingest(
        &quiet[one_short..],
        at + Duration::from_nanos(101_000_000 - 37_072),
    );
    let ReleaseTail::Through(t) = policy.next(&cap, at, Duration::ZERO) else {
        panic!("quiet after fractional release")
    };
    assert_eq!(t, FRESH);
    let crate::dictation::Finish::Transcribe(clip) = cap.finish_with_tail(at, t) else {
        panic!("expected clip")
    };
    // The 37,072 ns offset rounds to one extra sample at 16 kHz.
    assert_eq!(clip.samples.len(), 16_001 + one_short);
    assert_eq!(clip.tail_samples, one_short);
}

#[test]
fn missing_stale_or_invalid_input_preserves_the_original_timing() {
    let _silent = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(48000, true, false);
    cap.ingest(&sound(48000, 80, 0.001), at + FRESH);
    assert_eq!(
        CohereTail::default().next(&cap, at, Duration::ZERO),
        ReleaseTail::Through(FRESH)
    );
    let normal = cap.release_tail(at, Duration::ZERO);
    assert_eq!(normal, ReleaseTail::Waiting { growing: false });
    cap.ring_captured_through = Some(at);
    assert_eq!(CohereTail::default().next(&cap, at, Duration::ZERO), normal);
    cap.ring_captured_through = Some(at + FRESH);
    *cap.ring.back_mut().unwrap() = f32::NAN;
    assert_eq!(CohereTail::default().next(&cap, at, Duration::ZERO), normal);
    cap.ring.clear();
    assert_eq!(CohereTail::default().next(&cap, at, Duration::ZERO), normal);
}

#[test]
fn speech_in_a_late_packet_blocks_the_shortcut_even_beyond_the_cut() {
    let _silent = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(48000, true, false);
    let mut packet = sound(48000, 80, 0.001);
    packet.extend(sound(48000, 16, 0.1));
    cap.ingest(&packet, at + Duration::from_millis(96));
    let normal = cap.release_tail(at, Duration::ZERO);
    assert_eq!(normal, ReleaseTail::Waiting { growing: false });
    assert_eq!(CohereTail::default().next(&cap, at, Duration::ZERO), normal);
}
