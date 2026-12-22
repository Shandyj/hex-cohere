//! Extra checks for the opt-in Cohere Metal draft path. Steady background
//! noise can keep the energy gate open even after a phrase has finished.
//! Only the detector hears amplified samples.

use super::{
    CaptureInstant, DictationCapture, Duration, MAX_RELEASE_TAIL, POST_RELEASE_TAIL, ReleaseTail,
};
use crate::dictation::{
    CHUNK_GAP_TOLERANCE, PARAKEET_SAMPLE_RATE, PauseChunks, samples_for, try_resample_for_parakeet,
};
use crate::transcription::{
    pause_segmenter::{FRAME_SAMPLES, SpeechFrames},
    speech_detector::{self, WordEvidence},
};

const LOOKBACK: Duration = Duration::from_millis(240);
// Keep the unseen part well inside the guard's independent lookback.
const MAX_DRAFT_LAG: Duration = Duration::from_millis(120);
// Three Silero frames before key-up retain the start of a weak syllable.
const ONSET_CONTEXT: Duration = Duration::from_millis(96);
const FRESH: Duration = Duration::from_millis(80);

#[derive(Default)]
pub(in crate::dictation) struct CohereTail {
    checked: bool,
    extending: bool,
    deferred: bool,
}

impl CohereTail {
    /// Start at most one disposable request on the same engine that owns
    /// pause drafts. The audio owner never waits for its result.
    pub(in crate::dictation) fn begin(capture: &mut DictationCapture, at: CaptureInstant) -> Self {
        if let Some((range, end)) = draft_range(capture, at)
            && let Some(rec) = &mut capture.recording
            && let Some(chunks) = &mut rec.pause_chunks
        {
            chunks.draft_at_release(&rec.samples[range], end);
        }
        Self::default()
    }

    pub(in crate::dictation) fn next(
        &mut self,
        capture: &mut DictationCapture,
        at: CaptureInstant,
        tone: Duration,
    ) -> ReleaseTail {
        let normal = capture.release_tail(at, tone);
        let Some(rec) = capture.recording.as_ref() else {
            return normal;
        };
        if !rec.pause_chunks.as_ref().is_some_and(|c| c.quick_release())
            || rec.limit_reached
            || !rec.voice.heard_speech
            || rec.max_chunk_gap > CHUNK_GAP_TOLERANCE
        {
            return normal;
        }
        let Some(elapsed) = rec
            .recorded_through
            .and_then(|t| t.checked_duration_since(at))
        else {
            return normal;
        };
        if self.extending {
            return if elapsed < MAX_RELEASE_TAIL {
                ReleaseTail::Waiting { growing: true }
            } else {
                ReleaseTail::Through(MAX_RELEASE_TAIL)
            };
        }
        match normal {
            ReleaseTail::Waiting { growing: false }
                if !self.checked && (FRESH..POST_RELEASE_TAIL).contains(&elapsed) =>
            {
                self.checked = true;
                let can_defer = rec
                    .pause_chunks
                    .as_ref()
                    .is_some_and(|c| c.can_defer_release_draft());
                let room = release_audio(capture, elapsed, LOOKBACK)
                    .and_then(|w| check_room(&w, can_defer));
                let quiet = room == Some(Quiet::Steady);
                if let Some(chunks) = capture
                    .recording
                    .as_mut()
                    .and_then(|r| r.pause_chunks.as_mut())
                {
                    if room == Some(Quiet::DraftOnly) {
                        let extra = samples_for(POST_RELEASE_TAIL - FRESH, PARAKEET_SAMPLE_RATE);
                        self.deferred = chunks.defer_release_draft(extra);
                    }
                    if !self.deferred {
                        chunks.check_release_draft(quiet);
                    }
                }
                if quiet {
                    // Verify the whole arrival, but make the end independent of
                    // how a device grouped the same quiet samples into packets.
                    return ReleaseTail::Through(FRESH);
                }
            }
            ReleaseTail::Through(POST_RELEASE_TAIL)
                if (POST_RELEASE_TAIL..MAX_RELEASE_TAIL).contains(&elapsed) =>
            {
                let evidence = release_audio(capture, elapsed, ONSET_CONTEXT)
                    .and_then(|w| speech_detector::word_evidence(&w));
                if evidence == Some(WordEvidence::Ongoing) {
                    self.extending = true;
                    self.finish_deferred(capture, false);
                    return ReleaseTail::Waiting { growing: true };
                }
                if self.deferred {
                    let quiet = evidence == Some(WordEvidence::Quiet)
                        && release_audio(capture, elapsed, LOOKBACK)
                            .and_then(|w| check_room(&w, true))
                            .is_some();
                    self.finish_deferred(capture, quiet);
                }
            }
            _ => {}
        }
        normal
    }

    fn finish_deferred(&mut self, capture: &mut DictationCapture, quiet: bool) {
        if std::mem::take(&mut self.deferred)
            && let Some(chunks) = capture
                .recording
                .as_mut()
                .and_then(|r| r.pause_chunks.as_mut())
        {
            chunks.check_release_draft(quiet);
        }
    }
}

// The range excludes the resampler's initial delay. The expected end uses
// the same source-sample rounding as Recording::finish, in final-clip samples.
fn draft_range(
    capture: &DictationCapture,
    at: CaptureInstant,
) -> Option<(std::ops::Range<usize>, usize)> {
    // Both release channels share the fork source. Stable keeps the quiet
    // finish in next(), without submitting a provisional decode at key-up.
    if !crate::dev_build::is_dev_build() {
        return None;
    }
    let rec = capture.recording.as_ref()?;
    let chunks = rec.pause_chunks.as_ref()?;
    if !chunks.can_draft_at_release()
        || !rec.intentional
        || !rec.voice.heard_speech
        || rec.limit_reached
        || rec.max_chunk_gap > CHUNK_GAP_TOLERANCE
    {
        return None;
    }
    let elapsed = rec.recorded_through?.checked_duration_since(at)?;
    // A packet can straddle key-up. Exclude its post-release samples even
    // when they are already available to the 16 kHz stream.
    if elapsed >= FRESH
        || rec.source_rate == 0
        // A faster ordinary finish cannot authorize an 80 ms draft.
        || rec.quiet_release_candidate(at).is_some_and(|(_, tail)| tail < FRESH)
    {
        return None;
    }
    let rate = rec.source_rate;
    let through = rec.source_samples.checked_sub(samples_for(elapsed, rate))?;
    let released = through * PARAKEET_SAMPLE_RATE as usize / rate as usize;
    let available = rec.recorded_samples();
    let cut = available.min(released);
    let expected_end = released + samples_for(FRESH, PARAKEET_SAMPLE_RATE);
    if cut < PARAKEET_SAMPLE_RATE as usize / 2
        || expected_end > samples_for(PauseChunks::DRAFT_WINDOW, PARAKEET_SAMPLE_RATE)
        || released - cut > samples_for(MAX_DRAFT_LAG, PARAKEET_SAMPLE_RATE)
    {
        return None;
    }
    // Require quiet from 240 ms before the draft's own end through the
    // newest packet, including audio still buffered by the resampler.
    let lag = Duration::from_secs_f64((released - cut) as f64 / f64::from(PARAKEET_SAMPLE_RATE));
    let recent = release_audio(capture, elapsed, LOOKBACK + lag)?;
    check_room(&recent, chunks.full_metal())?;
    let start = rec.samples.len() - available;
    Some((start..start + cut, expected_end))
}

/// Read the existing microphone ring. The streaming resampler can still
/// be holding a partial block. Leave it untouched for the final decode.
fn release_audio(
    capture: &DictationCapture,
    elapsed: Duration,
    before: Duration,
) -> Option<Vec<f32>> {
    let rec = capture.recording.as_ref()?;
    let rate = capture.sample_rate;
    if rec.source_rate != rate
        || rec.recorded_through != capture.ring_captured_through
        || rec.source_samples < samples_for(elapsed + Duration::from_millis(500), rate)
    {
        return None;
    }
    let n = samples_for(before + elapsed, rate);
    let start = capture.ring.len().checked_sub(n)?;
    let audio: Vec<_> = capture.ring.range(start..).copied().collect();
    if !audio.iter().all(|s| s.is_finite()) {
        return None;
    }
    if rate == PARAKEET_SAMPLE_RATE {
        return Some(audio);
    }
    // The admission check has only the lookback guaranteed. A packet that
    // crosses key-up can lose a fractional sample during rate conversion.
    let required = if elapsed < FRESH {
        before
    } else {
        before + FRESH
    };
    try_resample_for_parakeet(&audio, rate)
        .ok()
        .filter(|w| w.len() >= samples_for(required, PARAKEET_SAMPLE_RATE))
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Quiet {
    Steady,
    // Only overlap a decode with the ordinary tail. Never end capture early.
    DraftOnly,
}

fn check_room(window: &[f32], allow_draft: bool) -> Option<Quiet> {
    if window.len() < FRAME_SAMPLES {
        return None;
    }
    // A rise from digital silence or a quiet microphone can be a new word.
    let mut lo = f32::INFINITY;
    let mut hi = f32::NEG_INFINITY;
    let (frames, partial) = window.as_chunks::<FRAME_SAMPLES>();
    let last = (!partial.is_empty()).then(|| &window[window.len() - FRAME_SAMPLES..]);
    for frame in frames.iter().map(|f| f.as_slice()).chain(last) {
        let level = SpeechFrames::level_db(frame).max(-90.);
        lo = lo.min(level);
        hi = hi.max(level);
    }
    let verdict = if hi <= -50. && hi - lo <= 18. {
        Quiet::Steady
    } else if allow_draft && hi <= -41. && hi - lo <= 28. {
        Quiet::DraftOnly
    } else {
        return None;
    };
    // One frame at half the normal speech threshold is enough to abstain.
    let raised: Vec<_> = window.iter().map(|x| (x * 32.).clamp(-1., 1.)).collect();
    let scores = speech_detector::release_scores(&raised)?;
    (!scores.is_empty()
        && scores
            .iter()
            .all(|&v| f64::from(v) < speech_detector::THRESHOLD / 2.))
    .then_some(verdict)
}

#[cfg(test)]
mod tests;
