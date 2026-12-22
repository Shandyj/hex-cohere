//! Rust runtime and FFI bindings for the macOS cohere-metal speech engine
//! (`native/cohere_metal/hex_cohere_metal.h`).

pub mod bundle;
pub(crate) mod support;
pub mod warm;

use std::ffi::{CStr, CString, c_char, c_float, c_void};
use std::ptr::{self, NonNull};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use color_eyre::eyre::{Result, bail, eyre};
use transcribe_cpp::CancelToken;

use crate::dictation::vocabulary::spelling_cache::SpellingCache;
use crate::transcription::models::{TranscriptionModelId, TranscriptionSelection};
use crate::transcription::{Heard, Transcript};

#[cfg(test)]
pub(crate) static LOADS: AtomicUsize = AtomicUsize::new(0);
static LIVE_ENGINES: AtomicUsize = AtomicUsize::new(0);

unsafe extern "C" {
    fn hex_cohere_metal_supported(reason: *mut *mut c_char) -> i32;
    fn hex_cohere_metal_load(folder_utf8: *const c_char, error: *mut *mut c_char) -> *mut c_void;
    fn hex_cohere_metal_transcribe_cancellable(
        engine: *mut c_void,
        samples: *const c_float,
        count: usize,
        language: *const c_char,
        token: *const c_void,
        cancelled: unsafe extern "C" fn(*const c_void) -> i32,
        error: *mut *mut c_char,
    ) -> *mut c_char;
    fn hex_cohere_metal_keep_warm_async() -> i32;
    fn hex_cohere_metal_release(engine: *mut c_void);
    fn hex_cohere_metal_free_string(string: *mut c_char);
}

unsafe extern "C" fn draft_cancelled(token: *const c_void) -> i32 {
    // The synchronous bridge calls back only with the non-null token it
    // borrowed from transcribe_raw. Cancellation can come from another thread.
    let token = unsafe { &*token.cast::<CancelToken>() };
    i32::from(token.is_cancelled())
}

/// Returns `None` when cohere-metal can run on this Mac, or a short
/// user-facing reason when it cannot.
pub fn unsupported_reason() -> Option<String> {
    support::reason()
}

fn probe_support() -> Option<String> {
    let mut reason = ptr::null_mut();
    let supported = unsafe { hex_cohere_metal_supported(&mut reason) };
    if supported == 1 {
        if !reason.is_null() {
            unsafe { hex_cohere_metal_free_string(reason) };
        }
        return None;
    }
    Some(
        take_string(reason)
            .unwrap_or_else(|| "cohere-metal is not supported on this Mac".to_string()),
    )
}

/// Queues one asynchronous keep-warm pass on the active cohere-metal engine.
/// Returns `true` when a pass was queued, `false` when skipped.
pub fn keep_warm_async() -> bool {
    unsafe { hex_cohere_metal_keep_warm_async() == 1 }
}

/// Whether at least one `CohereMetal` engine is currently loaded.
pub fn is_loaded() -> bool {
    LIVE_ENGINES.load(Ordering::Acquire) > 0
}

pub struct CohereMetal {
    // Only metadata-only test models have no native handle.
    engine: Option<NonNull<c_void>>,
    selection: TranscriptionSelection,
    spellings: SpellingCache,
}

// The Swift bridge serializes every cohere-metal call onto one serial dispatch
// queue, so moving the opaque handle across threads (e.g., to the dedicated
// inference thread) is safe.
unsafe impl Send for CohereMetal {}

impl CohereMetal {
    pub fn load(selection: &TranscriptionSelection) -> Result<Self> {
        if let Some(reason) = unsupported_reason() {
            bail!("Cohere Metal is unavailable on this Mac: {reason}");
        }
        if !bundle::is_installed(selection.model) {
            let model = crate::transcription::models::definition(selection.model);
            bail!("{} is not installed", model.name);
        }
        let folder = bundle::folder(selection.model)?;
        let folder_str = folder.to_str().ok_or_else(|| {
            eyre!(
                "cohere-metal model folder path is not valid UTF-8: {}",
                folder.display()
            )
        })?;
        let folder_c = CString::new(folder_str)?;
        let started = Instant::now();
        let mut error = ptr::null_mut();
        let raw = unsafe { hex_cohere_metal_load(folder_c.as_ptr(), &mut error) };
        let Some(engine) = NonNull::new(raw) else {
            return Err(take_error(error, "cohere-metal failed to load"));
        };
        if !error.is_null() {
            unsafe { hex_cohere_metal_free_string(error) };
        }
        #[cfg(test)]
        LOADS.fetch_add(1, Ordering::Relaxed);
        LIVE_ENGINES.fetch_add(1, Ordering::AcqRel);
        warm::loaded_changed();
        tracing::info!(
            model = selection.model.as_str(),
            load_ms = started.elapsed().as_millis(),
            "loaded cohere-metal transcription model"
        );
        Ok(Self {
            engine: Some(engine),
            selection: selection.clone(),
            spellings: SpellingCache::default(),
        })
    }

    #[cfg(test)]
    pub(crate) fn for_test(language: &str) -> Self {
        Self {
            engine: None,
            spellings: SpellingCache::default(),
            selection: TranscriptionSelection {
                model: TranscriptionModelId::CohereTranscribe2NanoMetal,
                language: language.into(),
            },
        }
    }

    /// The bridge receives the language per clip, including after a switch.
    pub(crate) fn set_language(&mut self, language: &str) {
        language.clone_into(&mut self.selection.language);
    }

    pub fn selection(&self) -> &TranscriptionSelection {
        &self.selection
    }

    pub fn matches_selection(&self, selection: &TranscriptionSelection) -> bool {
        &self.selection == selection
    }

    pub fn transcribe_with_language(&mut self, samples: &[f32]) -> Result<Heard> {
        let transcript = self.transcribe_transcript(samples, None)?;
        // Follow Apple Speech's precedent: cohere-metal takes an explicit
        // language rather than detecting one, so `Heard.language` stays None.
        Ok(transcript.text.into())
    }

    pub(crate) fn transcribe_transcript(
        &mut self,
        samples: &[f32],
        language_override: Option<&str>,
    ) -> Result<Transcript> {
        self.recognize(samples, language_override, None)
    }

    pub(crate) fn transcribe_draft(
        &mut self,
        samples: &[f32],
        cancel: &CancelToken,
    ) -> Result<Heard> {
        Ok(self.recognize(samples, None, Some(cancel))?.text.into())
    }

    fn recognize(
        &mut self,
        samples: &[f32],
        language_override: Option<&str>,
        cancel: Option<&CancelToken>,
    ) -> Result<Transcript> {
        let language = resolve_language(
            self.selection.model,
            language_override.unwrap_or(&self.selection.language),
        );
        let text = self.transcribe_raw(samples, language, cancel)?;
        let mut transcript = Transcript {
            text,
            ..Default::default()
        };
        // cohere-metal takes no vocabulary; Labs › Misheard as for every
        // model still writes each term in place of its listed spellings, and
        // Labs › Sound-alike vocabulary spells its names and split compounds
        // as listed.
        self.spellings.correct(&mut transcript);
        crate::dictation::vocabulary::correct_sound_alikes_in(&mut transcript, language);
        Ok(transcript)
    }

    fn transcribe_raw(
        &mut self,
        samples: &[f32],
        language: &'static str,
        cancel: Option<&CancelToken>,
    ) -> Result<String> {
        let language_c = CString::new(language)?;
        let token = cancel.map_or(ptr::null(), |token| ptr::from_ref(token).cast());
        let started = Instant::now();
        let mut error = ptr::null_mut();
        warm::inference(true);
        let raw = unsafe {
            hex_cohere_metal_transcribe_cancellable(
                self.engine.expect("native cohere-metal engine").as_ptr(),
                samples.as_ptr(),
                samples.len(),
                language_c.as_ptr(),
                token,
                draft_cancelled,
                &mut error,
            )
        };
        warm::inference(false);
        if raw.is_null() {
            return Err(take_error(error, "cohere-metal transcription failed"));
        }
        if !error.is_null() {
            unsafe { hex_cohere_metal_free_string(error) };
        }
        let text = take_string(raw).unwrap_or_default();
        tracing::info!(
            audio_ms = samples.len() / 16,
            transcribe_ms = started.elapsed().as_millis(),
            language,
            "transcribed clip with cohere-metal"
        );
        Ok(text)
    }
}

impl Drop for CohereMetal {
    fn drop(&mut self) {
        if let Some(engine) = self.engine {
            LIVE_ENGINES.fetch_sub(1, Ordering::AcqRel);
            warm::loaded_changed();
            unsafe { hex_cohere_metal_release(engine.as_ptr()) };
        }
    }
}

/// cohere-metal requires a concrete ISO 639-1 language code: use the requested
/// language when the catalog model supports it, otherwise fall back to `"en"`.
fn resolve_language(model: TranscriptionModelId, language: &str) -> &'static str {
    let model = crate::transcription::models::definition(model);
    model
        .languages
        .iter()
        .copied()
        .find(|&supported| supported == language)
        .unwrap_or("en")
}

fn take_string(ptr: *mut c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    let value = unsafe { CStr::from_ptr(ptr) }
        .to_string_lossy()
        .into_owned();
    unsafe { hex_cohere_metal_free_string(ptr) };
    Some(value)
}

fn take_error(error: *mut c_char, fallback: &str) -> color_eyre::Report {
    eyre!(take_string(error).unwrap_or_else(|| fallback.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::transcription::models::AUTO_LANGUAGE;

    #[test]
    fn the_bridge_sees_cancellation_through_the_borrowed_draft_token() {
        let running = CancelToken::new();
        let capture = running.clone();
        let token = ptr::from_ref(&running).cast();
        // The bridge holds this pointer only during the synchronous call.
        assert_eq!(unsafe { draft_cancelled(token) }, 0);
        capture.cancel();
        assert_eq!(unsafe { draft_cancelled(token) }, 1);
    }

    #[test]
    fn activate_reuses_the_loaded_handle_and_rejects_invalid_language_changes() {
        use crate::transcription::{Transcriber, WarmTranscriber};
        let mut model =
            WarmTranscriber::serving(Transcriber::CohereMetal(CohereMetal::for_test("en")));
        let mut selection = TranscriptionSelection {
            model: TranscriptionModelId::CohereTranscribe2NanoMetal,
            language: "fr".into(),
        };
        let Transcriber::CohereMetal(metal) = model.activate(&selection).unwrap() else {
            panic!("unexpected runtime");
        };
        assert!(
            metal.engine.is_none(),
            "the metadata-only handle was replaced"
        );
        assert_eq!(metal.selection(), &selection);
        selection.language = "zz".into();
        assert!(model.activate(&selection).is_err());
        assert_eq!(model.cohere_metal_selection().unwrap().language, "fr");
    }

    #[test]
    fn resolve_language_keeps_every_supported_cohere_language() {
        for id in [
            TranscriptionModelId::CohereTranscribe2NanoMetal,
            TranscriptionModelId::CohereTranscribe2Metal,
        ] {
            let model = crate::transcription::models::definition(id);
            assert!(!model.languages.is_empty());
            for &code in model.languages.iter() {
                assert_eq!(resolve_language(id, code), code);
            }
        }
    }

    #[test]
    fn resolve_language_falls_back_to_english_for_auto_or_unsupported() {
        for id in [
            TranscriptionModelId::CohereTranscribe2NanoMetal,
            TranscriptionModelId::CohereTranscribe2Metal,
        ] {
            assert_eq!(resolve_language(id, AUTO_LANGUAGE), "en");
            assert_eq!(resolve_language(id, ""), "en");
            assert_eq!(resolve_language(id, "ru"), "en");
            assert_eq!(resolve_language(id, "sv"), "en");
            assert_eq!(resolve_language(id, "unknown"), "en");
        }
    }

    #[test]
    fn is_loaded_starts_false_without_engines() {
        assert!(!is_loaded());
    }

    pub(super) fn read_wav_16k_mono(path: &std::path::Path) -> Vec<f32> {
        let mut reader = hound::WavReader::open(path)
            .unwrap_or_else(|error| panic!("open WAV {}: {error}", path.display()));
        let spec = reader.spec();
        assert_eq!(spec.channels, 1, "expected mono WAV");
        assert_eq!(spec.sample_rate, 16_000, "expected 16 kHz WAV");
        match spec.sample_format {
            hound::SampleFormat::Float => reader
                .samples::<f32>()
                .map(|sample| sample.expect("read f32 sample"))
                .collect(),
            hound::SampleFormat::Int => {
                let scale = (1_i64 << (spec.bits_per_sample - 1)) as f32;
                reader
                    .samples::<i32>()
                    .map(|sample| sample.expect("read int sample") as f32 / scale)
                    .collect()
            }
        }
    }

    /// Whole-clip speed of cohere-metal against the GGUF Nano (or the model
    /// ids in `HEX_BENCH_MODELS`, comma-separated) on the same clips, each
    /// loaded and called as dictation's whole-clip path does. Two warm-up
    /// runs, then ten timed; `HEX_BENCH_OUT` appends one JSON line per model
    /// and clip. Always run with `--release` so Rust post-processing and FFI
    /// match shipped builds:
    ///
    /// ```sh
    /// GGML_METAL_TENSOR_DISABLE=1 HEX_APPLICATION_SUPPORT_DIR=<folder whose models/ holds both> \
    ///   HEX_COHERE_METAL_BENCH_WAVS=short.wav:long.wav cargo test --release --locked --bin hex -- \
    ///   cohere_metal::tests::whole_clip_speed --ignored --nocapture --test-threads=1
    /// ```
    #[test]
    #[ignore]
    fn whole_clip_speed() {
        assert!(
            std::env::var_os("HEX_APPLICATION_SUPPORT_DIR").is_some(),
            "set HEX_APPLICATION_SUPPORT_DIR so user Hex data is untouched"
        );
        let wavs = std::env::var_os("HEX_COHERE_METAL_BENCH_WAVS")
            .expect("set HEX_COHERE_METAL_BENCH_WAVS to colon-separated 16 kHz mono WAVs");
        let clips: Vec<_> = std::env::split_paths(&wavs)
            .map(|path| (path.clone(), read_wav_16k_mono(&path)))
            .collect();
        let models: Vec<TranscriptionModelId> = match std::env::var("HEX_BENCH_MODELS") {
            Ok(ids) => ids
                .split(',')
                .map(|id| id.trim().parse().expect("a model id"))
                .collect(),
            Err(_) => vec![
                TranscriptionModelId::CohereTranscribe2NanoMetal,
                TranscriptionModelId::CohereTranscribe2Nano,
            ],
        };
        for model in models {
            let selection = TranscriptionSelection {
                model,
                language: "en".into(),
            };
            let mut transcriber = crate::transcription::Transcriber::load_selection(&selection)
                .unwrap_or_else(|error| panic!("load {}: {error:#}", model.as_str()));
            for (path, samples) in &clips {
                let mut times = Vec::new();
                let mut text = String::new();
                for run in 0..12 {
                    let input = samples.clone();
                    let started = std::time::Instant::now();
                    text = transcriber
                        .transcribe_with_language(input)
                        .expect("transcribe")
                        .text;
                    if run >= 2 {
                        times.push(started.elapsed().as_secs_f64() * 1000.0);
                    }
                }
                times.sort_by(f64::total_cmp);
                let median_ms = times[times.len() / 2];
                let p90_ms = times[(times.len() * 9).div_ceil(10) - 1];
                if let Some(out) = std::env::var_os("HEX_BENCH_OUT") {
                    use std::io::Write;
                    let line = serde_json::json!({
                        "model": model.as_str(),
                        "clip": path.display().to_string(),
                        "audio_s": samples.len() as f64 / 16_000.0,
                        "median_ms": median_ms,
                        "p90_ms": p90_ms,
                        "text": text.trim(),
                    });
                    let mut file = std::fs::OpenOptions::new()
                        .create(true)
                        .append(true)
                        .open(out)
                        .expect("open HEX_BENCH_OUT");
                    writeln!(file, "{line}").expect("write HEX_BENCH_OUT");
                }
                eprintln!(
                    "{} | {} ({:.1} s) | median {:.1} ms, p90 {:.1}, min {:.1}, max {:.1} | {}",
                    model.as_str(),
                    path.file_name().unwrap_or_default().to_string_lossy(),
                    samples.len() as f64 / 16_000.0,
                    median_ms,
                    p90_ms,
                    times[0],
                    times[times.len() - 1],
                    text.trim()
                );
            }
        }
    }
}
