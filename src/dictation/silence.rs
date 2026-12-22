use super::{DictationClip, Duration, LevelGate, PARAKEET_SAMPLE_RATE, SILENCE_THRESHOLD_DBFS};

impl DictationClip {
    /// Whether the capture holds no speech worth transcribing: its loudest
    /// window stays below the fixed threshold with no sustained run over the
    /// clip's own noise floor, or, once the speech detector is installed, the
    /// detector finds no speech in it (a key click, the start tone, a noisy
    /// room, or a microphone turned down too far). A quiet clip that only
    /// passed the relative path also needs the detector to confirm speech;
    /// without one, it is discarded as before. A detector's "no speech" is
    /// overruled when the live stream already showed words (#4084), or when a
    /// second of the clip is voiced over a raised steady background such as a
    /// fan (#4284); a stock phrase decoded from such a clip is dropped. Such a
    /// capture is discarded quietly, with no tone or note; the log has the
    /// measured level, noise floor, relative threshold, and run length.
    pub fn is_near_silent(&self) -> bool {
        let gate = LevelGate::measure(self.released());
        let level_dbfs = gate.loudest_dbfs;
        if !gate.passes() {
            let evidence = self.silence_evidence();
            let source = self.source.as_deref();
            let ms =
                |duration: Option<Duration>| duration.map(|duration| duration.as_millis() as u64);
            let (noise_floor_dbfs, relative_threshold_dbfs) = gate.logged_levels();
            tracing::info!(
                level_dbfs,
                threshold_dbfs = SILENCE_THRESHOLD_DBFS,
                noise_floor_dbfs,
                relative_threshold_dbfs,
                sustained_ms = gate.sustained_ms(),
                audio_ms = self.duration_ms(),
                pre_press_ms = self.press_samples as u64 * 1_000 / u64::from(PARAKEET_SAMPLE_RATE),
                pre_press_dbfs = evidence.pre_press_dbfs,
                post_press_dbfs = evidence.post_press_dbfs,
                zero_fraction = evidence.zero_fraction,
                peak = evidence.peak,
                device = source.map(|source| source.device.as_str()),
                sample_rate = self.timeline.source_rate,
                press_lead_ms = self.timeline.press_lead_ms,
                release_lead_ms = self.timeline.release_lead_ms,
                max_chunk_gap_ms = self.timeline.max_chunk_gap.as_millis() as u64,
                stream_age_ms = ms(source.and_then(|source| source.stream_age)),
                since_discontinuity_ms = ms(source.and_then(|source| source.since_discontinuity)),
                since_glitch_ms = ms(source.and_then(|source| source.since_glitch)),
                "discarded near-silent dictation without transcribing it"
            );
            return true;
        }
        let released = self.samples.len().saturating_sub(self.tail_samples);
        if self
            .pause_chunks
            .as_ref()
            .is_some_and(|chunks| chunks.confirmed_speech(released))
        {
            return false;
        }
        let started = std::time::Instant::now();
        match crate::transcription::speech_detector::contains_speech(&self.samples[..released]) {
            // The detector can miss a whisper the live stream already heard
            // as words (#4084). The model's own words over audio that passed
            // the level gate outweigh its verdict; an empty final transcript
            // still ends as one.
            Some(false) if self.live_text_heard_words() => {
                tracing::info!(
                    level_dbfs,
                    speech_threshold = crate::transcription::speech_detector::THRESHOLD,
                    audio_ms = self.duration_ms(),
                    vad_ms = started.elapsed().as_millis() as u64,
                    "kept dictation the speech detector heard no speech in: its live text has words"
                );
                false
            }
            // Speech a few dB over steady background noise (#4284).
            Some(false)
                if crate::transcription::noisy_speech::keeps_clip(
                    &self.samples[..released],
                    level_dbfs,
                    started,
                ) =>
            {
                false
            }
            Some(false) => {
                let peak = self.samples[..released]
                    .iter()
                    .fold(0.0_f32, |peak, sample| peak.max(sample.abs()));
                tracing::info!(
                    level_dbfs,
                    silence_threshold_dbfs = SILENCE_THRESHOLD_DBFS,
                    peak_dbfs = 20.0 * peak.max(f32::MIN_POSITIVE).log10(),
                    speech_threshold = crate::transcription::speech_detector::THRESHOLD,
                    audio_ms = self.duration_ms(),
                    vad_ms = started.elapsed().as_millis() as u64,
                    "discarded dictation without detected speech"
                );
                true
            }
            Some(true) => {
                tracing::debug!(
                    audio_ms = self.duration_ms(),
                    vad_ms = started.elapsed().as_millis() as u64,
                    "speech detected in dictation"
                );
                false
            }
            None if !gate.reaches_fixed_threshold() => {
                let (noise_floor_dbfs, relative_threshold_dbfs) = gate.logged_levels();
                tracing::info!(
                    level_dbfs,
                    threshold_dbfs = SILENCE_THRESHOLD_DBFS,
                    noise_floor_dbfs,
                    relative_threshold_dbfs,
                    sustained_ms = gate.sustained_ms(),
                    audio_ms = self.duration_ms(),
                    "discarded quiet dictation: no speech detector to confirm it"
                );
                true
            }
            None => false,
        }
    }
}
