//! A disposable whole-clip decode. Never advances the permanent segmenter,
//! writes the seam cache, or borrows the permanent chunks' cancel token.
use super::*;
use crate::transcription::models::TranscriptionModelId;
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
    floor: f32,
    terms: Vec<String>,
    selection: TranscriptionSelection,
    cancel: CancelToken,
    output: Arc<OnceLock<Heard>>,
    confirmed: Arc<AtomicUsize>,
}

impl Drop for Draft {
    fn drop(&mut self) {
        self.cancel.cancel();
    }
}

impl Draft {
    // The final clip includes audio the stream never saw, including a
    // possibly partial last frame. Never infer quiet from a new tail's own
    // noise floor. Require both quiet levels and a negative speech verdict.
    pub(super) fn take(self, clip: &[f32]) -> Option<Heard> {
        let tail = clip.get(self.cut..)?;
        let quiet =
            |frame: &[f32]| SpeechFrames::quiet_at(SpeechFrames::level_db(frame), self.floor);
        // Check the final partial frame with its preceding context. Even
        // a single sample measured on its own would have zero AC energy.
        let (frames, partial) = tail.as_chunks::<FRAME_SAMPLES>();
        if clip.len() > LIMIT
            || self.cancel.is_cancelled()
            || !frames.iter().all(|frame| quiet(frame))
            || (!partial.is_empty() && !quiet(&clip[clip.len() - FRAME_SAMPLES..]))
            || !speech_detector::holds_no_speech(tail)
        {
            return None;
        }
        #[cfg(target_os = "macos")]
        if speech_detector::possible_word(tail, false) != Some(false) {
            return None;
        }
        self.output.get().cloned()
    }
}

impl PauseChunks {
    /// Called only for an intentional hotkey hold, before feeding its backlog.
    pub(crate) fn enable_drafts(&mut self, enabled: bool, whole: bool) {
        if enabled
            && !whole
            && self.selection.model == TranscriptionModelId::CohereTranscribe2NanoMetal
        {
            #[cfg(target_os = "macos")]
            {
                self.quick_release = true;
                self.segmenter
                    .preserve_context(std::time::Duration::from_secs(35));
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
                .is_some_and(|d| d.confirmed.load(Ordering::Acquire) <= released)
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
        if draft.confirmed.load(Ordering::Acquire) != draft.cut {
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
        if self.sealed_end != 0 || audio.len() > LIMIT {
            self.discard_draft();
            return;
        }
        let Some(scout) = &mut self.scout else { return };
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
        if scout.stopped
            || scout.active < ACTIVE
            || scout.quiet < PAUSE
            || scout.draft.is_some()
            || scout.busy.load(Ordering::Acquire) != 0
            || crate::dictation::screen_vocabulary::awaiting_read()
        {
            return;
        }
        let cut = scout.scanned;
        let floor = audio[cut - PAUSE * FRAME_SAMPLES..cut]
            .as_chunks::<FRAME_SAMPLES>()
            .0
            .iter()
            .map(|frame| SpeechFrames::level_db(frame))
            .fold(f32::INFINITY, f32::min);
        let draft = Draft {
            cut,
            floor: floor.min(-55.),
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
            samples: audio[..cut].to_vec(),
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
