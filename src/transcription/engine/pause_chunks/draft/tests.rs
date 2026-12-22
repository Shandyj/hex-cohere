use super::*;
use crate::transcription::engine::{ModelSlot, Reply, TranscriptionEngine};
use crate::transcription::models::TranscriptionModelId;
use crate::transcription::pause_segmenter::tests::utterance;
use crate::transcription::{Transcriber, WarmTranscriber};
use std::sync::mpsc::{self, Receiver};

fn setup(
    model: TranscriptionModelId,
    enabled: bool,
    whole: bool,
) -> (PauseChunks, Receiver<Command>) {
    let selection = TranscriptionSelection {
        model,
        language: "en".into(),
    };
    let (tx, rx) = mpsc::channel();
    let mut chunks =
        PauseChunks::new(7, selection, Arc::default(), tx).with_screen_terms(|| vec!["Hex".into()]);
    chunks.enable_drafts(enabled, whole);
    (chunks, rx)
}

fn metal() -> (PauseChunks, Receiver<Command>) {
    setup(
        TranscriptionModelId::CohereTranscribe2NanoMetal,
        true,
        false,
    )
}

fn short() -> Vec<f32> {
    utterance(&[(1_800, 400)], f32::NEG_INFINITY)
}

fn next(rx: &Receiver<Command>) -> PreEncodeChunk {
    let Command::PreEncodeChunk(chunk) = rx.try_recv().unwrap() else {
        panic!("expected one decode")
    };
    chunk
}

fn complete(chunk: PreEncodeChunk, expected: &[f32]) {
    let _speech = speech_detector::override_for_test(Some(true));
    let mut cache = None;
    handle_chunk(&mut cache, chunk, |_, audio, _| {
        assert_eq!(audio, expected);
        Ok("draft".into())
    });
    assert!(cache.is_none());
}

fn model() -> WarmTranscriber {
    WarmTranscriber::serving(Transcriber::CohereMetal(
        crate::cohere_metal::CohereMetal::for_test("en"),
    ))
}

#[test]
fn hit_skips_offline_and_resumed_speech_including_the_release_tail_runs_the_whole_clip() {
    let engine = TranscriptionEngine::start(model()).unwrap();
    for tail in [vec![0.; 640], utterance(&[(480, 0)], -70.), vec![0., 0.1]] {
        let (mut chunks, rx) = metal();
        let mut audio = short();
        chunks.observe(&audio);
        assert_eq!(chunks.sealed_end(), 0);
        complete(next(&rx), &audio);
        assert!(chunks.confirmed_speech(audio.len()));
        assert!(!chunks.confirmed_speech(audio.len() - 1));
        assert!(chunks.reusable_for(&chunks.selection, &["Hex".into()], false));
        let hit = tail.iter().all(|x| *x == 0.);
        audio.extend(tail);
        let expected = audio.clone();
        let result = engine
            .finish_with_chunks(
                None,
                Some(chunks),
                audio,
                Box::new(move |_, audio| {
                    assert!(!hit, "a clean draft must not decode again");
                    assert_eq!(audio, expected);
                    Ok("full".into())
                }),
            )
            .unwrap()
            .wait()
            .unwrap();
        assert_eq!(result.text, if hit { "draft" } else { "full" });
    }
}

#[test]
fn only_opted_in_metal_without_whole_dictation_drafts() {
    use TranscriptionModelId::*;
    for (model, enabled, whole) in [
        (CohereTranscribe2NanoMetal, false, false),
        (CohereTranscribe2NanoMetal, true, true),
        (CohereTranscribe2Nano, true, false),
    ] {
        let (mut chunks, rx) = setup(model, enabled, whole);
        chunks.observe(&short());
        assert!(rx.try_recv().is_err());
        assert!(chunks.into_finish().is_none());
    }
}

#[test]
fn terms_language_model_cancel_gap_and_short_tap_invalidate_drafts() {
    let (mut chunks, rx) = metal();
    chunks.observe(&short()[..1600]);
    assert!(rx.try_recv().is_err());
    chunks.observe(&short());
    let command = next(&rx);
    assert!(!chunks.reusable_for(&chunks.selection, &[], false));
    let mut changed = chunks.selection.clone();
    changed.language = "fr".into();
    assert!(!chunks.reusable_for(&changed, &["Hex".into()], false));
    changed.model = TranscriptionModelId::CohereTranscribe2Nano;
    assert!(!chunks.reusable_for(&changed, &["Hex".into()], false));
    drop(chunks);
    assert!(command.cancel.is_cancelled());
    let (mut chunks, rx) = metal();
    chunks.observe(&short());
    chunks.discard_draft();
    assert!(next(&rx).cancel.is_cancelled());
    assert!(chunks.into_finish().is_none());
}

#[test]
fn one_pending_decode_and_a_fresh_draft_only_after_speech_resumes() {
    let (mut chunks, rx) = metal();
    let mut audio = short();
    chunks.observe(&audio);
    let first = next(&rx);
    audio.extend(short());
    chunks.observe(&audio);
    assert!(first.cancel.is_cancelled());
    assert!(rx.try_recv().is_err());
    handle_chunk(&mut None, first, |_, _, _| panic!("cancelled draft"));
    audio.extend([0.; FRAME_SAMPLES]);
    chunks.observe(&audio);
    complete(next(&rx), &audio);
    audio.extend([0.; FRAME_SAMPLES]);
    chunks.observe(&audio);
    assert!(rx.try_recv().is_err());
    assert_eq!(chunks.draft().unwrap().cut, audio.len() - FRAME_SAMPLES);
}

#[test]
fn sealing_a_permanent_prefix_supersedes_the_draft() {
    let (mut chunks, rx) = metal();
    // Exercise the seam path even for this short fixture.
    chunks.segmenter = PauseSegmenter::for_dictation();
    let audio = utterance(&[(5_200, 800)], f32::NEG_INFINITY);
    chunks.observe(&audio[..5_600 * 16]);
    let draft = next(&rx);
    chunks.observe(&audio);
    assert!(draft.cancel.is_cancelled());
    let sealed = next(&rx);
    assert!(sealed.draft.is_none());
    assert_eq!(sealed.samples, &audio[..chunks.sealed_end()]);
    assert_eq!(chunks.submitted_chunks(), 1);
    assert!(chunks.into_finish().unwrap().draft.is_none());
}

#[test]
fn unstarted_unconfirmed_and_failed_drafts_are_never_reused() {
    for verdict in [None, Some(false), Some(true)] {
        let (mut chunks, rx) = metal();
        chunks.observe(&short());
        let _guard = speech_detector::override_for_test(verdict);
        handle_chunk(&mut None, next(&rx), |_, _, _| Err("failed".into()));
        assert_eq!(
            chunks.confirmed_speech(short().len()),
            verdict == Some(true)
        );
        if let Some(finish) = chunks.into_finish() {
            assert!(finish.draft.unwrap().take(&short()).is_none());
        }
    }
    let (mut chunks, rx) = metal();
    chunks.observe(&short());
    assert!(chunks.into_finish().is_none());
    assert!(next(&rx).cancel.is_cancelled());
}

#[test]
fn each_unchanged_suffix_runs_silero_once_even_when_skipped() {
    for speech in [false, true] {
        let (mut chunks, rx) = metal();
        // Exercise the seam path even for this short fixture.
        chunks.segmenter = PauseSegmenter::for_dictation();
        let mut audio = utterance(&[(5_200, 800)], f32::NEG_INFINITY);
        chunks.observe(&audio);
        let mut cache = None;
        let _guard = speech_detector::override_for_test(Some(true));
        handle_chunk(&mut cache, next(&rx), |_, _, _| Ok("prefix".into()));
        assert!(chunks.confirmed_speech(audio.len()));
        if speech {
            audio.extend(short());
        }
        let finish = chunks.into_finish().unwrap();
        let slot = ModelSlot::loaded(model());
        let mut worker = Worker {
            held: Arc::new(std::sync::Mutex::new(slot.snapshot())),
            slot,
            idle_since: Instant::now(),
            running: Default::default(),
            stalled: Arc::default(),
            requests: Arc::default(),
            preload_available: Arc::default(),
            dictating: Arc::default(),
            chunk_cache: cache,
        };
        let (reply, response) = mpsc::channel();
        let _tail = speech_detector::override_for_test(Some(speech));
        let before = speech_detector::calls_for_test();
        worker.run_chunked_finish(
            finish,
            audio,
            Box::new(move |_, _| {
                assert!(speech);
                Ok("tail".into())
            }),
            Job {
                cancel: CancelToken::new(),
                reply,
            },
        );
        assert!(matches!(response.recv(), Ok(Reply::Started)));
        assert!(matches!(response.recv(), Ok(Reply::Done(Ok(_)))));
        assert_eq!(speech_detector::calls_for_test() - before, 1);
    }
}

#[test]
fn in_flight_draft_finishes_before_its_fifo_release() {
    let (mut chunks, rx) = metal();
    let audio = short();
    chunks.observe(&audio);
    let _speech = speech_detector::override_for_test(Some(true));
    let mut finish = None;
    handle_chunk(&mut None, next(&rx), |_, _, _| {
        finish = chunks.into_finish();
        Ok("completed".into())
    });
    let draft = finish.unwrap().draft.unwrap();
    assert_eq!(draft.take(&audio).unwrap().text, "completed");
}

#[test]
fn the_pause_scout_stops_at_release_or_after_ten_seconds() {
    let (mut chunks, rx) = metal();
    chunks.stop_drafting();
    chunks.observe(&short());
    assert!(rx.try_recv().is_err());
    let (mut chunks, rx) = metal();
    chunks.observe(&utterance(&[(9800, 400)], f32::NEG_INFINITY));
    assert!(rx.try_recv().is_err());
}

#[test]
fn release_requires_both_the_fresh_audio_verdict_and_the_exact_end() {
    let prefix = utterance(&[(10_100, 400)], f32::NEG_INFINITY);
    let end = prefix.len() + 1_280;
    for (verified, len, speech, hit) in [
        (true, end, Some(false), true),
        (false, end, Some(false), false),
        (true, end - 1, Some(false), false),
        (true, end + 1, Some(false), false),
        (true, end, Some(true), false),
        (true, end, None, false),
    ] {
        let (mut chunks, rx) = metal();
        chunks.observe(&prefix);
        chunks.stop_drafting();
        chunks.draft_at_release(&prefix, end);
        complete(next(&rx), &prefix);
        assert!(!chunks.confirmed_speech(prefix.len()));
        if verified {
            chunks.check_release_draft(true);
            assert!(chunks.confirmed_speech(prefix.len()));
        }
        assert!(!chunks.reusable_for(&chunks.selection, &[], false));
        let mut clip = prefix.clone();
        clip.resize(len, 0.001);
        let _verdict = speech_detector::override_for_test(speech);
        let result = chunks
            .into_finish()
            .and_then(|finish| finish.draft?.take(&clip));
        assert_eq!(result.is_some(), hit);
        assert!(rx.try_recv().is_err());
    }
}

#[test]
fn a_failed_fresh_check_cancels_the_running_draft_before_finish() {
    let (mut chunks, rx) = setup(TranscriptionModelId::CohereTranscribe2Metal, true, false);
    let prefix = short();
    chunks.stop_drafting();
    chunks.draft_at_release(&prefix, prefix.len() + 1_280);
    let command = next(&rx);
    assert!(!command.cancel.is_cancelled());
    chunks.check_release_draft(false);
    assert!(command.cancel.is_cancelled());
    assert!(
        !chunks.can_draft_at_release(),
        "still draining the first request"
    );
    assert!(chunks.into_finish().is_none());
}

#[test]
fn release_does_not_compete_with_a_pause_or_a_cancelled_request_still_running() {
    let prefix = short();
    for resumed in [false, true] {
        let (mut chunks, rx) = metal();
        chunks.observe(&prefix);
        let pause = next(&rx);
        if resumed {
            chunks.observe(&[prefix.clone(), short()].concat());
            assert!(pause.cancel.is_cancelled());
        }
        chunks.stop_drafting();
        assert!(!chunks.can_draft_at_release());
        chunks.draft_at_release(&prefix, prefix.len() + 1_280);
        assert!(rx.try_recv().is_err());
        if !resumed {
            complete(pause, &prefix);
            assert!(chunks.confirmed_speech(prefix.len()));
        }
    }
}

#[test]
fn release_respects_the_lab_and_cancels_work_that_never_started() {
    use TranscriptionModelId::*;
    let prefix = short();
    for (model, enabled, whole) in [
        (CohereTranscribe2NanoMetal, false, false),
        (CohereTranscribe2NanoMetal, true, true),
        (CohereTranscribe2Nano, true, false),
    ] {
        let (mut chunks, rx) = setup(model, enabled, whole);
        chunks.stop_drafting();
        chunks.draft_at_release(&prefix, prefix.len() + 1_280);
        assert!(rx.try_recv().is_err());
    }
    let (mut chunks, rx) = metal();
    chunks.draft_at_release(&prefix, prefix.len() + 1_280);
    assert!(rx.try_recv().is_err());
    chunks.stop_drafting();
    chunks.draft_at_release(&prefix, prefix.len() + 1_280);
    chunks.check_release_draft(true);
    assert!(chunks.into_finish().is_none());
    assert!(next(&rx).cancel.is_cancelled());
}

#[test]
fn opted_in_metal_keeps_context_without_changing_the_regular_segmenter() {
    let sample = utterance(&[(5_200, 800)], f32::NEG_INFINITY);
    let (mut chunks, rx) = metal();
    assert!(chunks.quick_release());
    chunks.observe(&sample);
    assert_eq!(chunks.submitted_chunks(), 0);
    assert!(next(&rx).draft.is_some());

    let (mut ordinary, _rx) = setup(
        TranscriptionModelId::CohereTranscribe2NanoMetal,
        false,
        false,
    );
    assert!(!ordinary.quick_release());
    ordinary.observe(&sample);
    assert_eq!(ordinary.submitted_chunks(), 1);

    let (mut long, rx) = metal();
    long.observe(&utterance(&[(35 * 1_000 - 400, 800)], f32::NEG_INFINITY));
    assert_eq!(long.submitted_chunks(), 1);
    assert!(next(&rx).draft.is_none());
}

#[test]
fn draft_boundary_is_measured_in_complete_frames() {
    let (mut chunks, rx) = metal();
    let audio = utterance(&[(1_800, 300)], f32::NEG_INFINITY);
    chunks.observe(&audio[..audio.len() - 1]);
    assert!(rx.try_recv().is_err());
    chunks.observe(&audio);
    assert!(next(&rx).draft.is_some());
}

fn full() -> (PauseChunks, Receiver<Command>) {
    setup(TranscriptionModelId::CohereTranscribe2Metal, true, false)
}

#[test]
fn deferred_release_needs_a_new_verdict_and_the_later_exact_end() {
    let prefix = short();
    let end = prefix.len() + 1_280;
    for (verdict, extra, accepted) in [
        (None, 1_920, false),
        (Some(true), 0, false),
        (Some(true), 1_919, false),
        (Some(true), 1_920, true),
        (Some(false), 1_920, false),
    ] {
        let (mut chunks, rx) = full();
        chunks.stop_drafting();
        chunks.draft_at_release(&prefix, end);
        complete(next(&rx), &prefix);
        assert!(!chunks.defer_release_draft(PauseChunks::WINDOW_SAMPLES));
        assert!(chunks.defer_release_draft(1_920));
        assert!(!chunks.confirmed_speech(prefix.len()));
        if let Some(quiet) = verdict {
            chunks.check_release_draft(quiet);
        }
        let mut clip = prefix.clone();
        clip.resize(end + extra, 0.);
        let _quiet = speech_detector::override_for_test(Some(false));
        let result = chunks.into_finish().and_then(|f| f.draft?.take(&clip));
        assert_eq!(result.is_some(), accepted);
        assert!(rx.try_recv().is_err());
    }
    let (mut nano, _rx) = metal();
    nano.stop_drafting();
    nano.draft_at_release(&prefix, end);
    assert!(!nano.defer_release_draft(1_920));
}

#[test]
fn early_pause_keeps_the_original_window_boundary_with_or_without_drafts() {
    for enabled in [false, true] {
        let (mut chunks, rx) = setup(TranscriptionModelId::CohereTranscribe2Metal, enabled, false);
        let mut audio = utterance(&[(17_200, 1_400)], -64.);
        chunks.observe(&audio);
        let first = next(&rx);
        assert!(first.draft.is_none());
        assert_eq!(first.samples.len(), chunks.sealed_end());
        assert!(chunks.sealed_end() > 17 * 16_000);
        audio.extend(utterance(&[(8_000, 1_400), (6_000, 1_200)], -64.));
        let window = PauseChunks::WINDOW_SAMPLES;
        chunks.observe(&audio[..window - 1]);
        assert!(rx.try_recv().is_err());
        assert_eq!(chunks.submitted_chunks(), 1);
        chunks.observe(&audio[..window]);
        let second = next(&rx);
        assert!(second.draft.is_none());
        assert_eq!(
            first.samples.len() + second.samples.len(),
            chunks.sealed_end()
        );
        assert_eq!(chunks.submitted_chunks(), 2);
        assert_eq!(chunks.sealed_end(), 34_500 * 16);
    }
}

#[test]
fn the_release_packet_cannot_seal_a_second_request_behind_a_full_draft() {
    let (mut chunks, rx) = full();
    let mut audio = utterance(&[(17_200, 0)], -64.);
    chunks.observe(&audio);
    chunks.stop_drafting();
    chunks.draft_at_release(&audio, audio.len() + 1_280);
    assert!(next(&rx).draft.is_some());
    audio.extend(utterance(&[(0, 1_400)], -64.));
    chunks.observe(&audio);
    assert_eq!(chunks.sealed_end(), 0);
    assert!(rx.try_recv().is_err());
}

#[test]
fn full_model_window_cut_is_absolute_and_waits_for_one_more_sample() {
    let (mut chunks, rx) = full();
    let n = PauseChunks::WINDOW_SAMPLES;
    let mut audio = vec![0.; n];
    chunks.observe(&audio);
    assert!(rx.try_recv().is_err());
    audio.push(0.);
    chunks.observe(&audio);
    let first = next(&rx);
    assert_eq!(first.samples.len(), 30 * 16_000);
    assert!(first.draft.is_none());
    audio.resize(n + first.samples.len() + 1, 0.);
    chunks.observe(&audio);
    assert_eq!(next(&rx).samples.len(), 30 * 16_000);
    assert_eq!(chunks.sealed_end(), 60 * 16_000);
    assert!(rx.try_recv().is_err());
}

impl PauseChunks {
    /// Complete the microphone guard's single request without a real model.
    pub(crate) fn for_full_release_test() -> (Self, impl FnOnce() -> CancelToken) {
        let (chunks, rx) = full();
        (chunks, move || {
            let command = next(&rx);
            let cancel = command.cancel.clone();
            let samples = command.samples.clone();
            complete(command, &samples);
            assert!(rx.try_recv().is_err());
            cancel
        })
    }
}
