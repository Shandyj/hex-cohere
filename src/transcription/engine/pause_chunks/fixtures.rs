//! Dev's pause-cache regression tests construct plain chunks and finishes
//! directly. Keep those fixtures independent of the fork's draft metadata.
//! Both kinds of fixture run the real cache and worker functions.
use super::*;

pub(super) struct PreEncodeChunk {
    pub session: u64,
    pub selection: TranscriptionSelection,
    pub cancel: CancelToken,
    pub in_flight: Arc<AtomicUsize>,
    pub samples: Vec<f32>,
    pub screen_terms: Vec<String>,
}

impl From<PreEncodeChunk> for super::PreEncodeChunk {
    fn from(chunk: PreEncodeChunk) -> Self {
        Self {
            session: chunk.session,
            selection: chunk.selection,
            cancel: chunk.cancel,
            in_flight: chunk.in_flight,
            samples: chunk.samples,
            screen_terms: chunk.screen_terms,
            confirmed: Arc::new(AtomicUsize::new(usize::MAX)),
            draft: None,
        }
    }
}

pub(super) fn handle_chunk(
    cache: &mut Option<ChunkCache>,
    chunk: impl Into<super::PreEncodeChunk>,
    decode: impl FnOnce(&TranscriptionSelection, Vec<f32>, &CancelToken) -> Result<Heard, String>,
) {
    super::handle_chunk(cache, chunk.into(), decode);
}

pub(super) struct PauseChunkFinish {
    pub session: u64,
    pub sealed_end: usize,
    pub model: crate::transcription::models::TranscriptionModelId,
    pub cancel: CancelToken,
    pub screen_terms: Vec<String>,
}

impl From<&PauseChunkFinish> for super::PauseChunkFinish {
    fn from(finish: &PauseChunkFinish) -> Self {
        Self {
            session: finish.session,
            sealed_end: finish.sealed_end,
            model: finish.model,
            cancel: finish.cancel.clone(),
            screen_terms: finish.screen_terms.clone(),
            draft: None,
        }
    }
}
