//! Pause boundaries for the full Cohere Metal model. The first long pause
//! can hide a large prefix decode. Keep the remaining context together until
//! the original 35 s boundary, then take the next natural pause.

use super::{PauseChunks, PauseSegmenter};
use crate::transcription::models::TranscriptionModelId;
use std::time::Duration;

pub(super) fn segmenter(model: TranscriptionModelId) -> PauseSegmenter {
    if model == TranscriptionModelId::CohereTranscribe2Metal {
        // Short breaths often separate a name or a correction from its
        // context. Require a longer pause until close to the model window.
        PauseSegmenter::with_thresholds(
            Duration::from_secs(16),
            Duration::from_millis(1_100),
            Duration::from_secs(24),
            Duration::from_millis(600),
        )
    } else {
        PauseSegmenter::for_dictation()
    }
}

impl PauseChunks {
    pub(super) fn bounded_cut(&mut self, recorded: &[f32], pause: Option<usize>) -> Option<usize> {
        if !self.full_metal() || self.scanned <= self.sealed_end + Self::WINDOW_SAMPLES {
            return pause;
        }
        let start = self.sealed_end;
        let cut = start + quietest(&recorded[start..start + Self::WINDOW_SAMPLES]);
        self.segmenter.set_piece_start(cut);
        Some(cut)
    }
}

// Match Engine.split and the pinned feature extractor's 5 s overlap and
// 100 ms energy windows. The final window is excluded, ties choose the first.
// Commit only after seeing a sample past 35 s, just like whole-clip decoding.
fn quietest(window: &[f32]) -> usize {
    const SEARCH: usize = 5 * 16_000;
    const STEP: usize = 1_600;
    let start = window.len() - SEARCH;
    let mut cut = start;
    let mut lowest = f32::INFINITY;
    for offset in (start..window.len() - STEP).step_by(STEP) {
        let energy = window[offset..offset + STEP]
            .iter()
            .map(|sample| sample * sample)
            .sum::<f32>();
        let rms = (energy / STEP as f32).sqrt();
        if rms < lowest {
            lowest = rms;
            cut = offset;
        }
    }
    cut
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::transcription::pause_segmenter::{FRAME_SAMPLES, tests::utterance};

    #[test]
    fn short_breaths_keep_context_and_longer_speech_needs_less_of_a_pause() {
        for (spoken, required) in [(17_200, 1_100), (25_000, 600)] {
            let mut cutter = segmenter(TranscriptionModelId::CohereTranscribe2Metal);
            let audio = utterance(&[(spoken, required)], -64.);
            let last = audio.len() - FRAME_SAMPLES;
            assert_eq!(cutter.push(&audio[..last]), None);
            assert_eq!(
                cutter.push(&audio[last..]),
                Some((spoken + required / 2) * 16)
            );
        }
    }

    #[test]
    fn a_late_first_pause_does_not_create_a_tiny_second_piece() {
        let mut cutter = segmenter(TranscriptionModelId::CohereTranscribe2Metal);
        let audio = utterance(&[(32_000, 600), (2_000, 800), (1_600, 800)], -64.);
        let (first, rest) = audio.split_at(32_600 * 16);
        assert_eq!(cutter.push(first), Some(32_300 * 16));
        cutter.preserve_dictation_window(PauseChunks::DRAFT_WINDOW);
        // The pause at 35 s is too close to the first cut. The next pause
        // qualifies after 480 ms even though the new piece is under 18 s.
        assert_eq!(cutter.push(rest), Some(37_240 * 16));
        cutter.preserve_dictation_window(PauseChunks::DRAFT_WINDOW);
        assert_eq!(cutter.push(&utterance(&[(8_000, 1_400)], -64.)), None);
    }

    #[test]
    fn energy_search_skips_the_last_window_and_keeps_the_earliest_minimum() {
        let n = PauseChunks::WINDOW_SAMPLES;
        let mut audio = vec![0.1; n];
        audio[n - 1_600..].fill(0.);
        assert_eq!(quietest(&audio), 30 * 16_000);
        let first = n - 7 * 1_600;
        audio[first..first + 3 * 1_600].fill(0.01);
        assert_eq!(quietest(&audio), first);
    }
}
