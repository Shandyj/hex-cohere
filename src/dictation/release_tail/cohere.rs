//! Extra checks for the opt-in Cohere Metal draft path. Steady background
//! noise can keep the energy gate open even after a phrase has finished.
//! Only the detector hears amplified samples.

use super::{
    CaptureInstant, DictationCapture, Duration, MAX_RELEASE_TAIL, POST_RELEASE_TAIL, ReleaseTail,
};
use crate::dictation::{
    CHUNK_GAP_TOLERANCE, PARAKEET_SAMPLE_RATE, samples_for, try_resample_for_parakeet,
};
use crate::transcription::{
    pause_segmenter::{FRAME_SAMPLES, SpeechFrames},
    speech_detector,
};

const LOOKBACK: Duration = Duration::from_millis(240);
// Three Silero frames before key-up retain the start of a weak syllable.
const ONSET_CONTEXT: Duration = Duration::from_millis(96);
const FRESH: Duration = Duration::from_millis(80);

#[derive(Default)]
pub(in crate::dictation) struct CohereTail {
    checked: bool,
    extending: bool,
}

impl CohereTail {
    pub(in crate::dictation) fn next(
        &mut self,
        capture: &DictationCapture,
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
                if release_audio(capture, elapsed, LOOKBACK).is_some_and(|w| steady_room(&w)) {
                    // Verify the whole arrival, but make the end independent of
                    // how a device grouped the same quiet samples into packets.
                    return ReleaseTail::Through(FRESH);
                }
            }
            ReleaseTail::Through(POST_RELEASE_TAIL)
                if (POST_RELEASE_TAIL..MAX_RELEASE_TAIL).contains(&elapsed)
                    && release_audio(capture, elapsed, ONSET_CONTEXT)
                        .and_then(|w| speech_detector::possible_word(&w, true))
                        == Some(true) =>
            {
                self.extending = true;
                return ReleaseTail::Waiting { growing: true };
            }
            _ => {}
        }
        normal
    }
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
    try_resample_for_parakeet(&audio, rate)
        .ok()
        .filter(|w| w.len() >= samples_for(before + FRESH, PARAKEET_SAMPLE_RATE))
}

fn steady_room(window: &[f32]) -> bool {
    if window.len() < FRAME_SAMPLES {
        return false;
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
    if hi > -50. || hi - lo > 18. {
        return false;
    }
    // One frame at half the normal speech threshold is enough to abstain.
    let raised: Vec<_> = window.iter().map(|x| (x * 32.).clamp(-1., 1.)).collect();
    speech_detector::release_scores(&raised).is_some_and(|p| {
        !p.is_empty()
            && p.iter()
                .all(|&v| f64::from(v) < speech_detector::THRESHOLD / 2.)
    })
}

#[cfg(test)]
mod tests;
