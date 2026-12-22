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
fn stable_keeps_the_guard_without_starting_a_key_release_draft() {
    let _quiet = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(16_000, true, false);
    assert!(draft_range(&cap, at).is_some());
    let _stable = crate::dev_build::pretend_stable();
    assert!(draft_range(&cap, at).is_none());
    let mut policy = CohereTail::begin(&mut cap, at);
    assert!(
        cap.recording
            .as_ref()
            .unwrap()
            .pause_chunks
            .as_ref()
            .unwrap()
            .can_draft_at_release()
    );
    cap.ingest(&sound(16_000, 80, 0.001), at + FRESH);
    assert!(matches!(
        policy.next(&mut cap, at, Duration::ZERO),
        ReleaseTail::Through(FRESH)
    ));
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
            if let ReleaseTail::Through(t) = policy.next(&mut cap, at, Duration::ZERO) {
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
fn release_prefix_is_an_exact_part_of_the_finished_clip_even_across_key_up() {
    let _quiet = speech_detector::override_for_test(Some(false));
    for rate in [16_000, 24_000, 44_100, 48_000, 96_000] {
        let (mut cap, at) = recording(rate, true, false);
        let packet = sound(rate, 100, 0.001);
        let split = samples_for(Duration::from_millis(13), rate);
        cap.ingest(&packet[..split], at + Duration::from_millis(13));
        let rec = cap.recording.as_ref().unwrap();
        let (range, expected_end) = draft_range(&cap, at).unwrap();
        let prefix = rec.samples[range].to_vec();
        assert!(prefix.len() <= 16_000 && 16_000 - prefix.len() <= 1_920);
        cap.ingest(&packet[split..], at + Duration::from_millis(100));
        assert!(draft_range(&cap, at).is_none());
        let crate::dictation::Finish::Transcribe(clip) = cap.finish_with_tail(at, FRESH) else {
            panic!("expected clip")
        };
        assert_eq!(clip.samples.len(), expected_end, "{rate} Hz");
        assert_eq!(prefix, clip.samples[..prefix.len()]);
    }
}

#[test]
fn no_draft_on_missing_audio_excessive_lag_or_more_than_one_model_window() {
    let _quiet = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(16_000, true, false);
    assert!(draft_range(&cap, at + Duration::from_millis(1)).is_none());
    cap.recording
        .as_mut()
        .unwrap()
        .samples
        .truncate(16_000 - 1_921);
    assert!(draft_range(&cap, at).is_none());
    let rec = cap.recording.as_mut().unwrap();
    rec.source_samples = samples_for(PauseChunks::DRAFT_WINDOW - FRESH, 16_000);
    rec.samples.resize(rec.source_samples, 0.);
    assert!(draft_range(&cap, at).is_some());
    let rec = cap.recording.as_mut().unwrap();
    rec.source_samples += 1;
    rec.samples.push(0.);
    assert!(draft_range(&cap, at).is_none());
}

#[test]
fn a_quiet_prefix_is_insufficient_if_the_latest_microphone_packet_has_speech() {
    let _quiet = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(48_000, true, false);
    assert!(draft_range(&cap, at).is_some());
    cap.ingest(&sound(48_000, 10, 0.1), at + Duration::from_millis(10));
    assert!(draft_range(&cap, at).is_none());
}

#[test]
fn a_quiet_microphone_is_insufficient_if_the_draft_itself_ends_near_speech() {
    let _quiet = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(16_000, true, false);
    // Model 80 ms of buffered audio. A burst 290 ms before key-up lies
    // outside the release lookback, but inside the draft's own lookback.
    cap.recording
        .as_mut()
        .unwrap()
        .samples
        .truncate(16_000 - 1_280);
    assert!(draft_range(&cap, at).is_some());
    let burst = cap.ring.len() - 290 * 16;
    cap.ring[burst] = 0.4;
    assert!(draft_range(&cap, at).is_none());
}

#[test]
fn an_existing_faster_quiet_finish_does_not_start_a_redundant_decode() {
    let _quiet = speech_detector::override_for_test(Some(false));
    let (mut cap, at) = recording(16_000, true, false);
    let release = at + Duration::from_millis(500);
    cap.ingest(&[0.; 8_000], release);
    assert!(draft_range(&cap, release).is_none());
    cap.ingest(&[0.; 1_280], release + FRESH);
    assert_eq!(
        cap.release_tail(release, Duration::ZERO),
        ReleaseTail::Through(Duration::from_millis(40))
    );
}

#[test]
fn a_release_request_requires_continuous_intentional_capture_and_an_available_detector() {
    for (enabled, whole) in [(false, false), (true, true)] {
        let _quiet = speech_detector::override_for_test(Some(false));
        let (cap, at) = recording(16_000, enabled, whole);
        assert!(draft_range(&cap, at).is_none());
    }
    let (mut cap, at) = recording(16_000, true, false);
    assert!(draft_range(&cap, at).is_none());
    let _quiet = speech_detector::override_for_test(Some(false));
    cap.recording.as_mut().unwrap().intentional = false;
    assert!(draft_range(&cap, at).is_none());
    let rec = cap.recording.as_mut().unwrap();
    rec.intentional = true;
    rec.max_chunk_gap = CHUNK_GAP_TOLERANCE + Duration::from_millis(1);
    assert!(draft_range(&cap, at).is_none());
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
            CohereTail::default().next(&mut cap, at, Duration::ZERO),
            original
        );
    }
}

#[test]
fn an_energy_rise_or_nonfinite_partial_frame_cannot_end_capture() {
    let _silent = speech_detector::override_for_test(Some(false));
    let mut x = sound(16000, 320, 0.001);
    assert_eq!(check_room(&x, false), Some(Quiet::Steady));
    assert!(check_room(&x[..FRAME_SAMPLES - 1], false).is_none());
    x[FRAME_SAMPLES..2 * FRAME_SAMPLES].fill(0.);
    assert!(check_room(&x, false).is_none());
    let mut x = sound(16000, 320, 0.001);
    x.push(0.1);
    assert!(check_room(&x, false).is_none());
    *x.last_mut().unwrap() = f32::NAN;
    assert!(check_room(&x, false).is_none());
}

#[test]
fn suspected_quiet_speech_gets_a_bounded_extension() {
    let _speech = speech_detector::override_for_test(Some(true));
    let (mut cap, at) = recording(16000, true, false);
    let mut policy = CohereTail::default();
    for ms in (20..=600).step_by(20) {
        cap.ingest(&sound(16000, 20, 0.001), at + Duration::from_millis(ms));
        let decision = policy.next(&mut cap, at, Duration::ZERO);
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
        policy.next(&mut cap, at, Duration::ZERO),
        ReleaseTail::Waiting { growing: false }
    );
    cap.ingest(
        &quiet[one_short..],
        at + Duration::from_nanos(101_000_000 - 37_072),
    );
    let ReleaseTail::Through(t) = policy.next(&mut cap, at, Duration::ZERO) else {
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
        CohereTail::default().next(&mut cap, at, Duration::ZERO),
        ReleaseTail::Through(FRESH)
    );
    let normal = cap.release_tail(at, Duration::ZERO);
    assert_eq!(normal, ReleaseTail::Waiting { growing: false });
    cap.ring_captured_through = Some(at);
    assert_eq!(
        CohereTail::default().next(&mut cap, at, Duration::ZERO),
        normal
    );
    cap.ring_captured_through = Some(at + FRESH);
    *cap.ring.back_mut().unwrap() = f32::NAN;
    assert_eq!(
        CohereTail::default().next(&mut cap, at, Duration::ZERO),
        normal
    );
    cap.ring.clear();
    assert_eq!(
        CohereTail::default().next(&mut cap, at, Duration::ZERO),
        normal
    );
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
    assert_eq!(
        CohereTail::default().next(&mut cap, at, Duration::ZERO),
        normal
    );
}

#[test]
fn a_noisier_draft_never_shortens_capture_or_overrides_the_detector() {
    let window = sound(16_000, 340, 0.006);
    for verdict in [None, Some(true), Some(false)] {
        let _guard = speech_detector::override_for_test(verdict);
        assert!(check_room(&window, false).is_none());
        assert_eq!(
            check_room(&window, true) == Some(Quiet::DraftOnly),
            verdict == Some(false)
        );
        let mut rising = window.clone();
        rising.extend(sound(16_000, 20, 0.));
        assert!(check_room(&rising, true).is_none());
        let mut partial = window.clone();
        partial.push(f32::NAN);
        assert!(check_room(&partial, true).is_none());
    }
}

#[test]
fn a_deferred_draft_waits_for_the_full_tail_and_cancels_on_a_late_word() {
    for verdict in [Some(false), Some(true), None] {
        let _quiet = speech_detector::override_for_test(Some(false));
        let (mut cap, at) = recording(16_000, true, false);
        let (chunks, complete) = PauseChunks::for_full_release_test();
        cap.recording.as_mut().unwrap().pause_chunks = Some(Box::new(chunks));
        cap.limit_stream_to(at, POST_RELEASE_TAIL);
        let mut policy = CohereTail::begin(&mut cap, at);
        let cancel = complete();
        // A 20 dB change in the noise floor prevents an early finish.
        cap.ingest(&sound(16_000, 80, 0.0001), at + FRESH);
        assert_eq!(
            policy.next(&mut cap, at, Duration::ZERO),
            ReleaseTail::Waiting { growing: false }
        );
        assert!(policy.deferred);
        assert!(!cancel.is_cancelled());
        let _end = speech_detector::override_for_test(verdict);
        cap.ingest(&sound(16_000, 120, 0.0001), at + POST_RELEASE_TAIL);
        let expected = if verdict == Some(true) {
            ReleaseTail::Waiting { growing: true }
        } else {
            ReleaseTail::Through(POST_RELEASE_TAIL)
        };
        assert_eq!(policy.next(&mut cap, at, Duration::ZERO), expected);
        assert_eq!(cancel.is_cancelled(), verdict != Some(false));
        assert!(!policy.deferred);
    }
}
