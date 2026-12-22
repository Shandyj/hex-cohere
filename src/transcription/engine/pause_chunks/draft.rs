//! A disposable whole-clip decode. Never advances the permanent segmenter,
//! writes the seam cache, or borrows the permanent chunks' cancel token.
use super::*;
use crate::transcription::speech_detector;
use std::sync::OnceLock;

const LIMIT: usize = 10 * 16_000;
const ACTIVE: usize = 25; // 500 ms
const PAUSE: usize = 15; // 300 ms

#[derive(Default)]
pub(super) struct Scout {
    frames: SpeechFrames,
    stopped: bool,
    active: usize,
    quiet: usize,
    scanned: usize,
    // Independent from the two slots reserved for permanent chunks.
    busy: Arc<AtomicUsize>,
    draft: Option<Draft>,
}

pub(super) struct Draft {
    cut: usize,
    check: Check,
    terms: Vec<String>,
    selection: TranscriptionSelection,
    cancel: CancelToken,
    output: Arc<OnceLock<Heard>>,
    confirmed: Arc<AtomicUsize>,
}

enum Check {
    Pause {
        floor: f32,
    },
    // The release guard checks the microphone ring, including samples the
    // streaming resampler has not yet handed to this draft.
    #[cfg(target_os = "macos")]
    Release {
        expected_end: usize,
        verified: bool,
    },
}

impl Drop for Draft {
    fn drop(&mut self) {
        self.cancel.cancel();
    }
}

impl Draft {
    fn verified(&self) -> bool {
        match self.check {
            Check::Pause { .. } => true,
            #[cfg(target_os = "macos")]
            Check::Release { verified, .. } => verified,
        }
    }

    // The final clip includes audio the stream never saw, including a
    // possibly partial last frame. Never infer quiet from a new tail's own
    // noise floor. Require both quiet levels and a negative speech verdict.
    pub(super) fn take(self, clip: &[f32]) -> Option<Heard> {
        let tail = clip.get(self.cut..)?;
        if self.cancel.is_cancelled() || !self.verified() {
            return None;
        }
        match self.check {
            Check::Pause { floor } => {
                let quiet =
                    |frame: &[f32]| SpeechFrames::quiet_at(SpeechFrames::level_db(frame), floor);
                // Include context for a partial frame. A lone sample has zero AC energy.
                let (frames, partial) = tail.as_chunks::<FRAME_SAMPLES>();
                if clip.len() > LIMIT
                    || !frames.iter().all(|frame| quiet(frame))
                    || (!partial.is_empty() && !quiet(&clip[clip.len() - FRAME_SAMPLES..]))
                {
                    return None;
                }
            }
            #[cfg(target_os = "macos")]
            Check::Release { expected_end, .. } => {
                if clip.len() != expected_end {
                    return None;
                }
            }
        }
        if !speech_detector::holds_no_speech(tail) {
            return None;
        }
        #[cfg(target_os = "macos")]
        if speech_detector::word_evidence(tail) != Some(speech_detector::WordEvidence::Quiet) {
            return None;
        }
        self.output.get().cloned()
    }
}

impl PauseChunks {
    #[cfg(target_os = "macos")]
    pub(crate) const DRAFT_WINDOW: std::time::Duration = std::time::Duration::from_secs(35);

    #[cfg(target_os = "macos")]
    pub(super) const WINDOW_SAMPLES: usize = Self::DRAFT_WINDOW.as_secs() as usize * 16_000;

    #[cfg(target_os = "macos")]
    pub(crate) fn full_metal(&self) -> bool {
        self.selection.model
            == crate::transcription::models::TranscriptionModelId::CohereTranscribe2Metal
    }

    /// Called only for an intentional hotkey hold, before feeding its backlog.
    pub(crate) fn enable_drafts(&mut self, enabled: bool, whole: bool) {
        if enabled && !whole && self.selection.model.is_cohere_metal() {
            #[cfg(target_os = "macos")]
            {
                self.quick_release = true;
                if !self.full_metal() {
                    self.segmenter.preserve_context(Self::DRAFT_WINDOW);
                }
            }
            self.scout = Some(Scout::default());
        }
    }

    /// Remains true even after a discarded draft or a permanent chunk.
    #[cfg(target_os = "macos")]
    pub(crate) fn quick_release(&self) -> bool {
        self.quick_release
    }

    pub(crate) fn stop_drafting(&mut self) {
        #[cfg(target_os = "macos")]
        {
            // The last microphone packet can cross a pause boundary after
            // key-up. Do not start a second prefix decode behind the draft.
            self.stop_sealing = self.full_metal();
        }
        if let Some(scout) = &mut self.scout {
            scout.stopped = true;
        }
    }

    pub(crate) fn discard_draft(&mut self) {
        self.scout = None;
    }

    pub(crate) fn confirmed_speech(&self, released: usize) -> bool {
        self.confirmed.load(Ordering::Acquire) <= released
            || self
                .draft()
                .is_some_and(|d| d.verified() && d.confirmed.load(Ordering::Acquire) <= released)
    }

    pub(super) fn draft(&self) -> Option<&Draft> {
        self.scout.as_ref()?.draft.as_ref()
    }

    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub(super) fn draft_matches(&self, terms: &[String]) -> bool {
        self.draft().is_none_or(|d| d.terms == terms)
    }

    pub(super) fn finish_draft(&mut self) -> Option<PauseChunkFinish> {
        let draft = self.scout.take()?.draft?;
        // A request still queued behind other work is stale. The worker
        // publishes confirmation before decoding, and processes Finish in FIFO.
        if !draft.verified() || draft.confirmed.load(Ordering::Acquire) != draft.cut {
            return None;
        }
        Some(PauseChunkFinish {
            session: self.id,
            sealed_end: 0,
            model: self.selection.model,
            cancel: draft.cancel.clone(),
            screen_terms: vec![],
            draft: Some(Box::new(draft)),
        })
    }

    pub(super) fn observe_draft(&mut self, audio: &[f32]) {
        if self.sealed_end != 0 {
            self.discard_draft();
            return;
        }
        let Some(scout) = &mut self.scout else { return };
        // A key-up request has its own checks on the actual microphone ring.
        // Ordinary pause drafts still expire immediately on resumed speech.
        #[cfg(target_os = "macos")]
        if matches!(
            scout.draft.as_ref().map(|d| &d.check),
            Some(Check::Release { .. })
        ) {
            return;
        }
        if audio.len() > LIMIT {
            // Stop looking for pauses, retaining the shared in-flight slot
            // for the one possible key-up request.
            scout.draft = None;
            return;
        }
        for frame in audio[scout.scanned..].as_chunks::<FRAME_SAMPLES>().0 {
            scout.scanned += FRAME_SAMPLES;
            let level = scout.frames.classify(frame);
            scout.active += usize::from(level.speech);
            if level.quiet {
                scout.quiet += 1;
            } else {
                scout.quiet = 0;
                scout.draft = None;
            }
        }
        if scout.stopped || scout.active < ACTIVE || scout.quiet < PAUSE || scout.draft.is_some() {
            return;
        }
        let cut = scout.scanned;
        let floor = audio[cut - PAUSE * FRAME_SAMPLES..cut]
            .as_chunks::<FRAME_SAMPLES>()
            .0
            .iter()
            .map(|frame| SpeechFrames::level_db(frame))
            .fold(f32::INFINITY, f32::min);
        self.submit_draft(
            &audio[..cut],
            Check::Pause {
                floor: floor.min(-55.),
            },
        );
    }

    /// A pending or completed pause already owns this capture's single slot.
    #[cfg(target_os = "macos")]
    pub(crate) fn can_draft_at_release(&self) -> bool {
        self.quick_release
            && self.scout.as_ref().is_some_and(|s| {
                s.stopped && s.draft.is_none() && s.busy.load(Ordering::Acquire) == 0
            })
    }

    #[cfg(target_os = "macos")]
    pub(crate) fn draft_at_release(&mut self, samples: &[f32], expected_end: usize) {
        if self.can_draft_at_release() {
            self.submit_draft(
                samples,
                Check::Release {
                    expected_end,
                    verified: false,
                },
            );
        }
    }

    #[cfg(target_os = "macos")]
    pub(crate) fn can_defer_release_draft(&self) -> bool {
        self.full_metal()
            && self.draft().is_some_and(|d| {
                matches!(
                    d.check,
                    Check::Release {
                        verified: false,
                        ..
                    }
                )
            })
    }

    /// Keep a pending key-up decode until the ordinary tail completes. It
    /// remains unusable until the final microphone check and exact end match.
    #[cfg(target_os = "macos")]
    pub(crate) fn defer_release_draft(&mut self, extra_samples: usize) -> bool {
        if self.full_metal()
            && let Some(draft) = self.scout.as_mut().and_then(|s| s.draft.as_mut())
            && let Check::Release {
                expected_end,
                verified: false,
            } = &mut draft.check
            && let Some(end) = expected_end.checked_add(extra_samples)
            && end <= Self::WINDOW_SAMPLES
        {
            *expected_end = end;
            return true;
        }
        false
    }

    #[cfg(target_os = "macos")]
    pub(crate) fn check_release_draft(&mut self, quiet: bool) {
        if let Some(scout) = &mut self.scout
            && let Some(draft) = &mut scout.draft
            && let Check::Release { verified, .. } = &mut draft.check
        {
            if quiet {
                *verified = true;
            } else if self.selection.model
                == crate::transcription::models::TranscriptionModelId::CohereTranscribe2Metal
            {
                // This verdict is final. Drop cancels the draft while capture
                // is still waiting for the remainder of the release tail.
                scout.draft = None;
            }
        }
    }

    fn submit_draft(&mut self, samples: &[f32], check: Check) {
        let Some(scout) = &mut self.scout else { return };
        if self.sealed_end != 0
            || scout.draft.is_some()
            || scout.busy.load(Ordering::Acquire) != 0
            || crate::dictation::screen_vocabulary::awaiting_read()
        {
            return;
        }
        let draft = Draft {
            cut: samples.len(),
            check,
            terms: (self.screen_terms)(),
            selection: self.selection.clone(),
            cancel: CancelToken::new(),
            output: Arc::default(),
            confirmed: Arc::new(AtomicUsize::new(usize::MAX)),
        };
        let command = Command::PreEncodeChunk(PreEncodeChunk {
            session: self.id,
            selection: self.selection.clone(),
            cancel: draft.cancel.clone(),
            in_flight: scout.busy.clone(),
            samples: samples.to_vec(),
            screen_terms: draft.terms.clone(),
            confirmed: draft.confirmed.clone(),
            draft: Some(draft.output.clone()),
        });
        scout.busy.fetch_add(1, Ordering::AcqRel);
        self.requests.fetch_add(1, Ordering::AcqRel);
        if self.commands.send(command).is_ok() {
            scout.draft = Some(draft);
        } else {
            scout.busy.fetch_sub(1, Ordering::AcqRel);
        }
    }
}

impl Worker {
    pub(super) fn finish_speculation(
        &mut self,
        draft: Draft,
        clip: Vec<f32>,
        offline: Offline,
        started: Instant,
        job: Job,
    ) {
        self.chunk_cache = None;
        let active = self
            .slot
            .model_mut()
            .and_then(|model| held(model, &draft.selection))
            .is_some();
        let model = draft.selection.model;
        if active && let Some(heard) = draft.take(&clip) {
            job.finish(Ok(Transcribed {
                model: Some(model),
                text: heard.text.trim().to_owned(),
                language: heard.language,
                ocr_prompt: heard.ocr_prompt,
                source: Source::Chunked,
                finish_ms: started.elapsed().as_millis() as u64,
            }));
        } else {
            self.offline(clip, offline, Source::Offline, started, job);
        }
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests;
