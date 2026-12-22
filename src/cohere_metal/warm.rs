//! Keep-warm ticker while the dictation hotkey is held, and one-shot re-warm
//! after the Mac wakes from sleep.
//!
//! Metal pipelines, clocks and mapped weights can go cold after a period
//! of inactivity. The bridge primes both models at load. During a hold it
//! uses a lightweight weight read for the full model and the existing silent
//! pass for Nano. The capture thread never waits on the GPU.

use std::sync::{Arc, Condvar, LazyLock, Mutex, Once};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// Cadence of keep-warm ticks while the dictation shortcut is held.
const TICK_INTERVAL: Duration = Duration::from_millis(200);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Step {
    /// Not held: park until notified.
    Park,
    /// Held, next tick due after this delay.
    Wait(Duration),
    /// Held and due now: run one keep-warm pass.
    Tick,
}

/// Pure scheduling state for the keep-warm ticker.
#[derive(Debug)]
struct WarmState {
    interval: Duration,
    held: bool,
    generation: u64,
    inferring: bool,
    last_inference: Option<Instant>,
    next_tick: Option<Instant>,
}

impl WarmState {
    const fn new(interval: Duration) -> Self {
        Self {
            interval,
            held: false,
            generation: 0,
            inferring: false,
            last_inference: None,
            next_tick: None,
        }
    }

    /// Marks the shortcut as held. Returns `true` when transitioning from
    /// idle to held (scheduling an immediate tick at `now`). Repeated calls
    /// while already held are idempotent and return `false`.
    fn hold_started(&mut self, now: Instant) -> bool {
        if self.held {
            return false;
        }
        self.held = true;
        self.next_tick = Some(now);
        true
    }

    /// Marks the shortcut as released. Returns `true` when transitioning from
    /// held to idle. Repeated calls while idle are no-ops and return `false`.
    fn hold_ended(&mut self) -> bool {
        if !self.held {
            return false;
        }
        self.generation = self.generation.wrapping_add(1);
        self.held = false;
        self.next_tick = None;
        true
    }

    fn may_enqueue(&self, generation: u64, now: Instant) -> bool {
        self.held
            && self.generation == generation
            && !self.inferring
            && self
                .last_inference
                .is_none_or(|last| now.duration_since(last) >= Duration::from_millis(100))
    }

    /// Decides the worker's next action at `now`.
    fn step(&mut self, now: Instant) -> Step {
        if !self.held {
            return Step::Park;
        }
        let due = self.next_tick.unwrap_or(now);
        if now < due {
            return Step::Wait(due.duration_since(now));
        }
        self.next_tick = Some(now + self.interval);
        Step::Tick
    }
}

struct SharedState {
    warm: WarmState,
    stopped: bool,
}

struct Ticker {
    state: Mutex<SharedState>,
    wake: Condvar,
}

impl Ticker {
    fn new(interval: Duration) -> Self {
        Self {
            state: Mutex::new(SharedState {
                warm: WarmState::new(interval),
                stopped: false,
            }),
            wake: Condvar::new(),
        }
    }

    fn hold_started(&self) {
        let mut guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
        if guard.warm.hold_started(Instant::now()) {
            self.wake.notify_one();
        }
    }

    fn hold_ended(&self) {
        let mut guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
        if guard.warm.hold_ended() {
            self.wake.notify_one();
        }
    }

    #[cfg(test)]
    fn stop(&self) {
        let mut guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
        guard.stopped = true;
        guard.warm.hold_ended();
        self.wake.notify_one();
    }

    fn loaded_changed(&self) {
        let mut guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
        guard.warm.next_tick = None;
        self.wake.notify_one();
    }

    fn run(self: Arc<Self>, is_loaded: impl Fn() -> bool, keep_warm: impl Fn() -> bool) {
        let mut guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
        loop {
            if guard.stopped {
                break;
            }
            let step = if is_loaded() {
                guard.warm.step(Instant::now())
            } else {
                Step::Park
            };
            match step {
                Step::Park => {
                    guard = self
                        .wake
                        .wait(guard)
                        .unwrap_or_else(|error| error.into_inner());
                }
                Step::Wait(duration) => {
                    let (next, _) = self
                        .wake
                        .wait_timeout(guard, duration)
                        .unwrap_or_else(|error| error.into_inner());
                    guard = next;
                }
                Step::Tick => {
                    let generation = guard.warm.generation;
                    drop(guard);
                    let loaded = is_loaded();
                    guard = self.state.lock().unwrap_or_else(|error| error.into_inner());
                    // Serialize only the async enqueue with release. Once handed
                    // to Swift a pass cannot be recalled from its dispatch queue.
                    if loaded && guard.warm.may_enqueue(generation, Instant::now()) {
                        let _ = keep_warm();
                    }
                }
            }
        }
    }
}

fn spawn_ticker(
    name: &str,
    ticker: &Arc<Ticker>,
    is_loaded: impl Fn() -> bool + Send + 'static,
    keep_warm: impl Fn() -> bool + Send + 'static,
) -> Option<JoinHandle<()>> {
    let worker = Arc::clone(ticker);
    thread::Builder::new()
        .name(name.into())
        .spawn(move || worker.run(is_loaded, keep_warm))
        .inspect_err(|error| {
            tracing::warn!(%error, "could not spawn cohere-metal keep-warm thread");
        })
        .ok()
}

static TICKER: LazyLock<Arc<Ticker>> = LazyLock::new(|| Arc::new(Ticker::new(TICK_INTERVAL)));

/// Spawn only on the first successful load, never on the audio thread. A
/// hold can start or end before that load finishes. The same mutex protects
/// the hold and the wakeup so a release cannot be lost on reload.
pub(super) fn loaded_changed() {
    static START: Once = Once::new();
    START.call_once(|| {
        let _ = spawn_ticker(
            "cohere-metal-warm",
            &TICKER,
            super::is_loaded,
            super::keep_warm_async,
        );
    });
    TICKER.loaded_changed();
}

/// Never enqueue a periodic pass behind real inference on the serial GPU queue.
pub(super) fn inference(active: bool) {
    let mut guard = TICKER
        .state
        .lock()
        .unwrap_or_else(|error| error.into_inner());
    guard.warm.inferring = active;
    if !active {
        guard.warm.last_inference = Some(Instant::now());
    }
}

#[cfg(test)]
thread_local! {
    pub(crate) static HOLD_STARTS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

pub fn hold_started() {
    #[cfg(test)]
    HOLD_STARTS.with(|calls| calls.set(calls.get() + 1));
    TICKER.hold_started();
}

pub fn hold_ended() {
    TICKER.hold_ended();
}

/// Queues one asynchronous keep-warm pass when the Mac wakes from sleep and a
/// cohere-metal engine is loaded.
pub fn system_woke() {
    system_woke_with(super::is_loaded, super::keep_warm_async);
}

fn system_woke_with(is_loaded: impl FnOnce() -> bool, keep_warm: impl FnOnce() -> bool) -> bool {
    if !is_loaded() {
        return false;
    }
    let queued = keep_warm();
    tracing::debug!(queued, "queued cohere-metal keep-warm pass after wake");
    queued
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicBool, AtomicU8, AtomicU64, AtomicUsize, Ordering};

    use super::*;

    struct OwnedTicker {
        ticker: Arc<Ticker>,
        handle: Option<JoinHandle<()>>,
    }

    impl OwnedTicker {
        fn start(
            interval: Duration,
            is_loaded: impl Fn() -> bool + Send + 'static,
            keep_warm: impl Fn() -> bool + Send + 'static,
        ) -> Self {
            let ticker = Arc::new(Ticker::new(interval));
            let handle = spawn_ticker("cohere-metal-warm-test", &ticker, is_loaded, keep_warm)
                .expect("spawn test keep-warm ticker");
            Self {
                ticker,
                handle: Some(handle),
            }
        }
    }

    impl Drop for OwnedTicker {
        fn drop(&mut self) {
            self.ticker.stop();
            if let Some(handle) = self.handle.take() {
                let _ = handle.join();
            }
        }
    }

    #[test]
    fn state_parks_until_hold_ticks_every_interval_and_stops_on_end() {
        let t0 = Instant::now();
        let interval = Duration::from_millis(200);
        let mut state = WarmState::new(interval);

        assert_eq!(state.step(t0), Step::Park);
        assert!(!state.hold_ended(), "ending an idle hold is a no-op");

        assert!(state.hold_started(t0));
        assert!(
            !state.hold_started(t0 + Duration::from_millis(50)),
            "repeated hold_started while held is idempotent"
        );

        // First tick runs immediately when the hold starts, then waits 200 ms.
        assert_eq!(state.step(t0), Step::Tick);
        assert_eq!(
            state.step(t0 + Duration::from_millis(50)),
            Step::Wait(Duration::from_millis(150))
        );
        assert_eq!(state.step(t0 + Duration::from_millis(200)), Step::Tick);
        assert_eq!(
            state.step(t0 + Duration::from_millis(250)),
            Step::Wait(Duration::from_millis(150))
        );
        // Late wakeup triggers one tick and schedules the next from `now`,
        // avoiding burst catch-up ticks.
        assert_eq!(state.step(t0 + Duration::from_millis(900)), Step::Tick);
        assert_eq!(
            state.step(t0 + Duration::from_millis(950)),
            Step::Wait(Duration::from_millis(150))
        );

        assert!(state.hold_ended());
        assert!(!state.hold_ended(), "repeated hold_ended is a no-op");
        assert_eq!(state.step(t0 + Duration::from_millis(1_200)), Step::Park);

        // Starting a second hold ticks again immediately.
        assert!(state.hold_started(t0 + Duration::from_millis(2_000)));
        assert_eq!(state.step(t0 + Duration::from_millis(2_000)), Step::Tick);
    }

    #[test]
    fn release_invalidates_a_due_tick_even_across_a_new_hold() {
        let now = Instant::now();
        let mut state = WarmState::new(TICK_INTERVAL);
        state.hold_started(now);
        let queued = state.generation;
        assert_eq!(state.step(now), Step::Tick);
        state.hold_ended();
        assert!(!state.may_enqueue(queued, now));
        state.hold_started(now);
        assert!(!state.may_enqueue(queued, now));
        assert!(state.may_enqueue(state.generation, now));
    }

    #[test]
    fn periodic_warm_waits_for_real_inference_and_its_cooldown() {
        let now = Instant::now();
        let mut state = WarmState::new(TICK_INTERVAL);
        state.hold_started(now);
        state.inferring = true;
        assert!(!state.may_enqueue(state.generation, now));
        state.inferring = false;
        state.last_inference = Some(now);
        assert!(!state.may_enqueue(state.generation, now + Duration::from_millis(99)));
        assert!(state.may_enqueue(state.generation, now + Duration::from_millis(100)));
    }

    #[test]
    fn ticker_respects_loaded_flag_and_stops_after_hold_ended() {
        let loaded = Arc::new(AtomicBool::new(false));
        let calls = Arc::new(AtomicUsize::new(0));

        let owned = OwnedTicker::start(
            Duration::from_millis(15),
            {
                let loaded = Arc::clone(&loaded);
                move || loaded.load(Ordering::Acquire)
            },
            {
                let calls = Arc::clone(&calls);
                move || {
                    calls.fetch_add(1, Ordering::AcqRel);
                    true
                }
            },
        );

        // Holding while unloaded must not invoke keep_warm.
        owned.ticker.hold_started();
        thread::sleep(Duration::from_millis(60));
        assert_eq!(calls.load(Ordering::Acquire), 0);

        // Once loaded, ticks begin arriving while held.
        loaded.store(true, Ordering::Release);
        owned.ticker.loaded_changed();
        let deadline = Instant::now() + Duration::from_secs(1);
        while calls.load(Ordering::Acquire) < 3 && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(10));
        }
        assert!(
            calls.load(Ordering::Acquire) >= 3,
            "expected at least 3 ticks while held and loaded, got {}",
            calls.load(Ordering::Acquire)
        );

        // Repeated hold_started is harmless; hold_ended stops further ticks.
        owned.ticker.hold_started();
        owned.ticker.hold_ended();
        owned.ticker.hold_ended();
        // Allow any tick already executing outside the lock to return.
        thread::sleep(Duration::from_millis(20));
        let count_after_end = calls.load(Ordering::Acquire);
        thread::sleep(Duration::from_millis(80));
        assert_eq!(
            calls.load(Ordering::Acquire),
            count_after_end,
            "ticker must not keep firing after hold_ended"
        );
    }

    #[test]
    fn release_before_reload_does_not_revive_the_previous_hold() {
        let loaded = Arc::new(AtomicBool::new(false));
        let (send, ticks) = std::sync::mpsc::channel();
        let owned = OwnedTicker::start(
            Duration::from_millis(10),
            {
                let loaded = loaded.clone();
                move || loaded.load(Ordering::Acquire)
            },
            move || send.send(()).is_ok(),
        );
        owned.ticker.hold_started();
        owned.ticker.hold_ended();
        loaded.store(true, Ordering::Release);
        owned.ticker.loaded_changed();
        assert!(ticks.recv_timeout(Duration::from_millis(50)).is_err());
        owned.ticker.hold_started();
        ticks.recv_timeout(Duration::from_secs(1)).unwrap();
    }

    #[test]
    fn system_woke_only_warms_when_loaded() {
        let calls = AtomicUsize::new(0);
        assert!(!system_woke_with(
            || false,
            || {
                calls.fetch_add(1, Ordering::AcqRel);
                true
            }
        ));
        assert_eq!(calls.load(Ordering::Acquire), 0);

        assert!(system_woke_with(
            || true,
            || {
                calls.fetch_add(1, Ordering::AcqRel);
                true
            }
        ));
        assert_eq!(calls.load(Ordering::Acquire), 1);
    }

    #[test]
    fn public_hold_hooks_are_safe_noops_without_loaded_engine() {
        assert!(!super::super::is_loaded());
        hold_ended();
        hold_started();
        hold_started();
        hold_ended();
        system_woke();
    }

    /// Runtime check without the GUI: verifies that holding keep-warm for 1.5 s
    /// after a 20 s idle cooldown measurably reduces transcription latency vs
    /// transcribing cold after 20 s idle.
    ///
    /// Run with:
    /// `HEX_APPLICATION_SUPPORT_DIR="$(mktemp -d)" \`
    /// `HEX_COHERE_METAL_LOCAL_BUNDLE="$HOME/.cache/cohere-metal/nano-q8q4" \`
    /// `HEX_COHERE_METAL_TEST_WAV=/path/to/short.wav \`
    /// `cargo test --locked --bin hex -- cohere_metal::warm::tests::keep_warm_reduces_idle_transcription_latency --ignored --nocapture`
    #[test]
    #[ignore]
    fn keep_warm_reduces_idle_transcription_latency() {
        assert!(
            std::env::var_os("HEX_APPLICATION_SUPPORT_DIR").is_some(),
            "set HEX_APPLICATION_SUPPORT_DIR to a fresh temp folder so user Hex data is untouched"
        );
        let wav_path = PathBuf::from(
            std::env::var_os("HEX_COHERE_METAL_TEST_WAV")
                .expect("set HEX_COHERE_METAL_TEST_WAV to a 16 kHz mono WAV fixture"),
        );
        let samples = crate::cohere_metal::tests::read_wav_16k_mono(&wav_path);
        assert!(!samples.is_empty(), "WAV fixture is empty");

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(0);
        let installed = crate::cohere_metal::bundle::install(
            crate::transcription::models::TranscriptionModelId::CohereTranscribe2NanoMetal,
            &canceled,
            &downloaded,
            &stage,
        )
        .expect("install cohere-metal bundle into temp app support dir");
        eprintln!("installed bundle at {}", installed.display());

        let selection = crate::transcription::models::TranscriptionSelection {
            model: crate::transcription::models::TranscriptionModelId::CohereTranscribe2NanoMetal,
            language: "en".into(),
        };
        let mut engine =
            crate::cohere_metal::CohereMetal::load(&selection).expect("load CohereMetal engine");
        assert!(crate::cohere_metal::is_loaded());

        // (a) Cold after 20 s idle.
        eprintln!("idling 20 s before cold transcription...");
        thread::sleep(Duration::from_secs(20));
        let cold_started = Instant::now();
        let cold_heard = engine
            .transcribe_with_language(&samples)
            .expect("cold transcription");
        let cold_ms = cold_started.elapsed().as_secs_f64() * 1000.0;
        assert!(
            !cold_heard.text.trim().is_empty(),
            "cold transcription returned empty text"
        );

        // (b) After another 20 s idle, simulate a 1.5 s hotkey hold with keep-warm.
        eprintln!("idling 20 s before keep-warm hold...");
        thread::sleep(Duration::from_secs(20));
        hold_started();
        thread::sleep(Duration::from_millis(1_500));
        hold_ended();
        // Dictation transcribes after the post-release tail, by which time a
        // keep-warm pass in flight at release has finished.
        thread::sleep(crate::dictation::POST_RELEASE_TAIL);
        let warm_started = Instant::now();
        let warm_heard = engine
            .transcribe_with_language(&samples)
            .expect("warm transcription");
        let warm_ms = warm_started.elapsed().as_secs_f64() * 1000.0;
        assert!(
            !warm_heard.text.trim().is_empty(),
            "warm transcription returned empty text"
        );

        eprintln!(
            "cohere-metal 20s-idle benchmark: cold={cold_ms:.1} ms, keep_warm_1.5s={warm_ms:.1} ms"
        );
        assert!(
            warm_ms < cold_ms,
            "expected keep-warm transcription ({warm_ms:.1} ms) to be faster than cold ({cold_ms:.1} ms)"
        );
    }
}
