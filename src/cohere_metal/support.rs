//! App startup overlaps the first Metal device lookup with Rune startup.
//! Headless callers still get a definitive answer on their first query.

use std::sync::{Arc, OnceLock};

#[derive(Default)]
struct Probe(OnceLock<Option<String>>);

impl Probe {
    fn start(check: impl FnOnce() -> Option<String> + Send + 'static) -> Arc<Self> {
        let probe = Arc::new(Self::default());
        let worker = probe.clone();
        if let Err(error) = std::thread::Builder::new()
            .name("cohere-metal-support".into())
            .spawn(move || {
                let _ = worker.0.set(check());
            })
        {
            tracing::warn!(%error, "could not start cohere-metal support check");
            let _ = probe.0.set(Some("Could not check Metal support".into()));
        }
        probe
    }

    fn reason(&self) -> Option<String> {
        self.0
            .get()
            .cloned()
            .unwrap_or_else(|| Some("Checking Metal support".into()))
    }
}

static APP: OnceLock<Arc<Probe>> = OnceLock::new();

pub(crate) fn start() {
    APP.get_or_init(|| Probe::start(super::probe_support));
}

pub(crate) fn pending() -> bool {
    APP.get().is_some_and(|probe| probe.0.get().is_none())
}

pub(crate) fn wait() {
    if let Some(probe) = APP.get() {
        probe.0.wait();
    }
}

pub(super) fn reason() -> Option<String> {
    APP.get()
        .map_or_else(super::probe_support, |probe| probe.reason())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::transcription::{custom_models, models};
    use std::sync::mpsc;
    use std::time::Duration;

    #[test]
    fn probe_runs_off_thread_and_availability_does_not_wait_for_it() {
        let (started, thread_id) = mpsc::channel();
        let (release, blocked) = mpsc::channel();
        let probe = Probe::start(move || {
            started.send(std::thread::current().id()).unwrap();
            blocked.recv_timeout(Duration::from_secs(3)).unwrap();
            None
        });
        assert_ne!(thread_id.recv().unwrap(), std::thread::current().id());
        assert!(probe.reason().is_some());
        release.send(()).unwrap();
        assert!(probe.0.wait().is_none());
        assert!(probe.reason().is_none());
    }

    #[test]
    fn background_result_matches_the_bridge_and_preserves_the_saved_selection() {
        let saved = models::TranscriptionSelection {
            model: models::TranscriptionModelId::CohereTranscribe2NanoMetal,
            language: "fr".into(),
        };
        start();
        wait();
        let reason = reason();
        assert_eq!(reason, super::super::probe_support());
        if std::env::var("HEX_COHERE_METAL_UNSUPPORTED").as_deref() == Ok("1") {
            assert_eq!(
                reason.as_deref(),
                Some("Turned off by HEX_COHERE_METAL_UNSUPPORTED")
            );
        }
        assert_eq!(
            models::definition(saved.model).available(),
            reason.is_none()
        );
        models::validate_saved(&saved).unwrap();
        let running = custom_models::runnable(&saved);
        assert_eq!(running.language, "fr");
        assert_eq!(
            running.model,
            if reason.is_some() {
                models::TranscriptionModelId::CohereTranscribe2Nano
            } else {
                saved.model
            }
        );
        assert_eq!(custom_models::download_target(&saved), running);
        let settings = crate::app_settings::AppSettings {
            transcription: saved.clone(),
            ..Default::default()
        };
        settings.apply_runtime();
        assert_eq!(crate::app_settings::transcription_selection().1, running);
        assert_eq!(settings.transcription, saved);
        crate::app_settings::AppSettings::default().apply_runtime();
    }
}
