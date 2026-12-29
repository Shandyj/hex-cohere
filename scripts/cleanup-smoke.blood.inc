/// Copied only into the disposable test workspace by scripts/test-cleanup.sh.
/// Drive the actual General pane and live download/cleanup paths without a window.
namespace hex

priv fn smoke_cleanup_click(mut app: LiveRuntime, mut db: bsqlite.Database, which: str) -> bool
    needs { ui.WindowHost, hex_host.StatusHost, hex_host.AsrHost, hex_host.AudioHost, hex_host.HotkeyHost,
        hex_host.PasteHost, hex_net.LoopbackHttp, hex_net.ServiceDiscovery, std.sys.Fs, std.sys.Env, std.sys.Stdio }
{
    let snap = companion_snap(app.hud, app.settings, app.models.active_handle, host_now_ns())
    let lay = general_layout(app.history.width, snap, general_open_target(app.history))
    let row = general_pref_row(lay, 0)
    let btn = if which == "Switch" { row_switch_rect(row) } else { cleanup_button_rect(row, snap) }
    let fb = ui.engine.FrameBuffers.new()
    let tb: Vec<u8> = []
    draw_pref_rows(mut fb, mut tb, lay, snap, CompanionAnim.at_rest(snap, .Closed), Pointer {}, row, Palette.dark(), app.history.status_note)
    let labels = std.text.from_utf8(tb) ?? ""
    if !labels.contains("Clean up speech") { return false }
    if which != "Switch" && !labels.contains(which) { return false }
    if which == "Download" && !labels.contains("29 MB") { return false }
    if which == "Retry" && !labels.contains("Verification failed") { return false }
    let act = general_click(mut app.history, snap, btn.x + btn.w * 0.5, btn.y + btn.h * 0.5)
    let expected = if which == "Switch" {
        HistoryUiAction.ToggleCleanup
    } else if which == "Cancel" {
        HistoryUiAction.ModelDownload { act: .Cancel }
    } else {
        HistoryUiAction.ModelDownload { act: .Start { slot: MODEL_SLOT_CLEANUP } }
    }
    if act != expected { return false }
    let events: Vec<Event> = []
    let before = app.settings.cleanup_enabled
    apply_history_action(mut app, act, host_now_ns(), mut db, mut events)
    if !events.is_empty() { return false }
    if which == "Switch" {
        return app.settings.cleanup_enabled != before && load_text_setting(mut db, "cleanup_enabled") == .Some(bool_setting_val(!before))
    }
    app.downloads.active_job_id != 0 && app.settings.download.is_active_slot(MODEL_SLOT_CLEANUP)
}

priv fn smoke_cleanup_wait(mut app: LiveRuntime, wait_for_lock: bool) -> bool
    needs { hex_host.StatusHost, hex_host.AsrHost, hex_host.CleanupHost, std.sys.Fs, std.sys.Env, std.sys.Stdio }
{
    let limit = host_now_ns() + (if wait_for_lock { 5_000 } else { 240_000 }) * NS_PER_MS
    while host_now_ns() < limit {
        step_model_downloads(mut app)
        if wait_for_lock && app.settings.download.state == DL_STATE_WAITING_LOCK { return true }
        if app.downloads.active_job_id == 0 { return !wait_for_lock }
        host_sleep_ms(4)
    }
    false
}

/// The normal completion path stops at OfflineFinished. Never dispatch paste or save a take.
priv fn smoke_cleanup_finish(mut app: LiveRuntime, raw: str, expect_job: bool) -> str
    needs { hex_host.AsrHost, hex_host.PasteHost, hex_host.CleanupHost, std.sys.Stdio }
{
    let events: Vec<Event> = []
    let gen = app.machine.gen
    live_offline_final(mut app, raw, gen, 0, host_now_ns(), mut events)
    if (app.pending_cleanup is .Some) != expect_job { return "" }
    let limit = host_now_ns() + 2_000 * NS_PER_MS
    while app.pending_cleanup is .Some && host_now_ns() < limit {
        host_sleep_ms(1)
        poll_pending_cleanup(mut app, host_now_ns(), mut events)
    }
    // Even a failed window emits the raw result. The deliberate 1 ms polling
    // interval above makes the successful score/decode distinguishable.
    if events.len() != 1 || app.hud.last_raw_asr != raw || (app.hud.last_cleanup_ms > 0) != expect_job { return "" }
    if events[0] is Event.OfflineFinished { gen: completed, ok: true, text, .. } && completed == gen {
        return text.clone()
    }
    ""
}

pub fn run_cleanup_smoke() -> u8
    needs { ui.WindowHost, hex_host.StatusHost, hex_host.AsrHost, hex_host.AudioHost, hex_host.HotkeyHost,
        hex_host.PasteHost, hex_host.CleanupHost, hex_net.LoopbackHttp, hex_net.ServiceDiscovery,
        std.sys.Fs, std.sys.Env, std.sys.Stdio }
{
    let phase = env_or("CLEANUP_SMOKE_PHASE", "")
    let pack = env_or("CLEANUP_SMOKE_PACK", "")
    let home = env_or("HOME", "")
    let profile = env_or("BLOOD_HEX_HOME", "")
    if !std.os.macos() || !home.ends_with("/home") || !home.contains("/hex-cleanup.") ||
        env_or("CFFIXED_USER_HOME", "") != home || profile != path_join(home, "profile") ||
        shared_hex_data_dir_env() != path_join(home, "other") || env_or("BLOOD_HEX_SILENT", "") != "1" { return 2u8 }
    if phase != "full" && phase != "nano" && phase != "cancel" { return 3u8 }
    let restart = phase == "nano"
    let expected_pack = if restart { METAL_NANO_DIR } else { METAL_FULL_DIR }
    if path_basename(pack) != expected_pack { return 4u8 }
    let db_path = path_join(profile, "history.sqlite")
    let db = try { history_open(db_path)? } catch { _ => return 5u8 }
    defer { bsqlite.Database.close(move db) }
    host_asr_init_logging(false)
    defer { host_asr_shutdown() }
    let flags = LiveStartupFlags { model_pinned: true, no_model: false, shader_pending: false, cleanup_available: false, use_env_hex_dirs: true }
    let (path, ls, hs) = load_live_startup_settings(mut db, pack, home, db_path, .None, .None, "", flags)
    if path != pack || ls.blood_hex_home != profile || !lang_is_auto_or_empty(ls.model_lang) { return 6u8 }
    ls.app_modes_enabled = false
    hs.haptics_enabled = false
    let models = WarmModelPool.new(0, path, .Auto, ls.model_lang)
    let loader = cleanup_start_live(false, ls)
    let app = LiveRuntime {
        machine: DictationMachine.new(DictationConfig.default()), models: move models,
        cleanup: .None, cleanup_loader: move loader, settings: move ls,
        audio: AudioPipeline.new(), chunks: ChunkDecodeQueue.new(), pauses: LivePauseCapture.new(), media: MediaGuard.new(),
        paste_gate: PasteGate.new(), auto_submit: AutoSubmitGate.new(), panel: ui.Window.headless(.Dark), hud: move hs,
        companion: ui.Window.headless(.Dark), history: HistoryUiState.new(), menu: LiveStatusState.new(), status: 0,
    }
    defer {
        if app.downloads.active_job_id != 0 { host_download_cancel() }
        cancel_pending_cleanup(mut app)
        if app.cleanup is .Some(rt) { rt.close() }
        app.cleanup_loader.close()
        host_asr_free(app.models.active_handle)
    }
    app.history.height = 1800.0
    app.history.tab = .General
    if app.cleanup_loader.is_active() != restart || app.cleanup_loader.failed { return 7u8 }
    if phase == "cancel" {
        if !smoke_cleanup_click(mut app, mut db, "Download") || !smoke_cleanup_wait(mut app, true) { return 8u8 }
        if !smoke_cleanup_click(mut app, mut db, "Cancel") || !smoke_cleanup_wait(mut app, false) { return 9u8 }
        if app.history.status_note != "Download cancelled" || app.settings.download.failed_slot != 0 { return 10u8 }
        println("Cleanup download cancelled while waiting for the installer lock")
        return 0u8
    }
    if !restart {
        if !smoke_cleanup_click(mut app, mut db, "Download") || !smoke_cleanup_wait(mut app, false) { return 11u8 }
        if app.settings.download.failed_slot != MODEL_SLOT_CLEANUP + 1 || !app.history.status_note.contains("Checksum") { return 12u8 }
        if cleanup_path_exists(path_join(cleanup_models_dir(app.settings), "cleanup-v3")) { return 13u8 }
        if !smoke_cleanup_click(mut app, mut db, "Retry") || !smoke_cleanup_wait(mut app, false) { return 14u8 }
        if app.settings.download.failed_slot != 0 || !app.settings.download.cleanup_warming { return 15u8 }
        println("Cleanup checksum rejection, Retry, verified installation and loader startup passed")
    }
    let limit = host_now_ns() + 60_000 * NS_PER_MS
    while app.cleanup_loader.is_active() && host_now_ns() < limit {
        poll_cleanup_startup(mut app)
        if app.cleanup_loader.is_active() { host_sleep_ms(5) }
    }
    if !app.settings.cleanup_available || app.cleanup is .None || app.settings.download.cleanup_warming { return 16u8 }
    if app.settings.cleanup_enabled == restart || (restart && app.downloads.handled_job_id != 0) { return 17u8 }
    if validate_metal_pack(path) is .Err { return 18u8 }
    let handle = host_asr_load(path, true, 0)
    app.models.active_handle = handle
    if handle == 0 || asr_backend_tag(host_asr_get_caps(handle).backend) != "cohere-metal" { return 19u8 }
    let hint = runtime_language_for_model(path, app.settings.model_lang)
    if hint != "en" || !host_asr_set_language(handle, hint) { return 20u8 }
    let .Ok(wav) = read_wav_16k(path_join(home, "synthetic.wav")) else { return 21u8 }
    let .Ok(raw) = host_asr_offline(handle, wav.0.view_of()) else { return 22u8 }
    if !live_text_has_word(raw) { return 23u8 }
    let _ = app.machine.step(Event.StartRequested { is_tap_mode: true, app_bundle: "", t_ns: host_now_ns() })
    app.machine.phase = .Finalizing
    app.machine.waiting_offline = true
    let fixture = "We can, uh, ship today."
    if restart {
        if smoke_cleanup_finish(mut app, fixture, false) != fixture { return 24u8 }
        if !smoke_cleanup_click(mut app, mut db, "Switch") { return 25u8 }
    }
    // Swift's clean mode can already make the edit. Run its actual output
    // through the live gate, then check a deterministic filler at that same seam.
    let actual = smoke_cleanup_finish(mut app, raw, true)
    if !live_text_has_word(actual) { return 26u8 }
    if smoke_cleanup_finish(mut app, fixture, true) != "We can ship today." { return 27u8 }
    if !smoke_cleanup_click(mut app, mut db, "Switch") { return 28u8 }
    if smoke_cleanup_finish(mut app, fixture, false) != fixture || smoke_cleanup_finish(mut app, raw, false) != raw { return 29u8 }
    if restart && !smoke_cleanup_click(mut app, mut db, "Switch") { return 30u8 }
    println("Cleanup ${phase} backend=cohere-metal synthetic_changed=${actual != raw} fixture_changed=true off_bypass=true persisted=true")
    0u8
}
