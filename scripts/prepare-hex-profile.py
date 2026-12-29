#!/usr/bin/env python3
"""Prepare an unused profile offline. Never replace an existing profile or execute user scripts."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile

LABS = {
    "keep_on_clipboard": "keep_on_clipboard", "copy_only": "copy_only",
    "return_to_app": "return_to_app", "toggle_stop_immediately": "toggle_stop_immediately",
    "cancel_any_mode": "cancel_any_mode", "keep_cancelled_words": "keep_cancelled_words",
    "unload_idle": "unload_idle", "spoken_formatting": "spoken_formatting_enabled",
    "spoken_symbols": "spoken_symbols_enabled", "filler_words": "filler_words_enabled",
    "tech_words": "tech_words_enabled", "strip_trailing_period": "strip_trailing_period",
    "history_stats_strip": "history_stats_strip", "meeting_exclude_dictation": "meeting_exclude_dictation",
    "hide_meeting_menu_bar_timer": "hide_meeting_menu_bar_timer",
    "confirm_quick_access_delete": "confirm_quick_access_delete",
    "screenshot_auto_close": "screenshot_auto_close", "cohere_pause_draft": "metal_pause_drafts",
}
GENERAL = {"clean_up_what_i_say": "cleanup_enabled", "avoid_bluetooth_microphone": "avoid_bt_hfp",
           "show_dock_icon": "show_dock_icon"}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def settings(source):
    path = source / "settings.json"
    require(path.resolve() == path and not path.is_symlink(), "Linked settings are not supported")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_size <= 16 << 20,
                "Invalid settings input")
        data = f.read((16 << 20) + 1)
        require(len(data) == info.st_size and info.st_mtime_ns == path.stat().st_mtime_ns,
                "Settings changed while reading")
    return json.loads(data)


def vocabulary(profiles):
    terms, rules = [], {}
    for prefs in profiles:
        defaults = prefs.get("dictation_processing", {}).get("default_mode", {})
        for item in prefs.get("vocabulary", []) + defaults.get("vocabulary", []):
            if isinstance(item, str):
                terms.append(item)
            else:
                terms.append({"term": item["term"], "sounds_like": item.get("sounds_like", [])})
        for rule in defaults.get("replacements", []):
            phrase = rule["matched_phrase"].strip()
            if phrase:
                rules.setdefault(phrase.casefold(), {"matched_phrase": phrase, "output": rule["output"]})
    # Import only these fields. No speech scripts, hotkeys, routing, commands or history.
    return {"vocabulary": terms, "dictation_processing": {"default_mode": {"replacements": list(rules.values())}}}


def prefs_from(primary, recording, sync):
    out = {}
    labs = primary.get("labs", {})
    for obj, mapping in ((primary, GENERAL), (labs, LABS)):
        for key, dest in mapping.items():
            if type(obj.get(key)) is bool:
                out[dest] = str(int(obj[key]))
    minutes = labs.get("unload_idle_minutes")
    if type(minutes) is int and 1 <= minutes <= 120:
        out["unload_idle_minutes"] = str(minutes)
    out["save_audio"] = str(int(recording))
    out["local_history_sync"] = str(int(sync))
    # Keep the idle microphone closed on a fresh profile, independent of retention.
    out["keep_mic_open"] = "0"
    return out


def prepare(args):
    profile = args.profile
    require(profile.is_absolute() and profile.resolve() == profile and profile.name == "Hex Metal"
            and not os.path.lexists(profile), "Choose a fresh, unlinked Hex Metal directory")
    require(profile.parent.is_dir() and profile.parent.stat().st_uid == os.getuid(), "Check destination owner")
    app = args.app
    require(app.name == "Hex Metal.app" and app.is_absolute() and app.resolve() == app, "Invalid app path")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", '-R=identifier "com.shandyj.hex-metal.blood"',
                    str(app)], check=True, capture_output=True)
    exe = app / "Contents/MacOS/blood-hex"
    sources = [settings(x) for x in args.rust]
    payload = vocabulary(sources)
    preferences = prefs_from(sources[0], args.keep_recordings, args.sync)
    with tempfile.TemporaryDirectory(dir=profile.parent, prefix=".hex-prepare-") as tmp:
        home = Path(tmp)
        target = home / "Hex Metal"
        target.mkdir(mode=0o700)
        db_path = target / "history.sqlite"
        environment = {"PATH": "/usr/bin:/bin", "HOME": tmp, "CFFIXED_USER_HOME": tmp,
                       "TMPDIR": tmp, "BLOOD_HEX_SILENT": "1"}

        def cli(*argv):
            subprocess.run([exe, "--db", db_path, *argv], cwd=tmp, env=environment, stdin=subprocess.DEVNULL,
                           timeout=45, check=True, capture_output=True)

        source = home / "sanitised"
        source.mkdir()
        (source / "settings.json").write_text(json.dumps(payload, ensure_ascii=False))
        cli("--import-hex", source)
        for key, value in preferences.items():
            cli("--setting", key, value)
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "Integrity check failed")
            require(db.execute("SELECT count(*) FROM transcripts").fetchone() == (0,), "Unexpected history")
            values = dict(db.execute("SELECT key, value FROM settings"))
        require(all(values.get(k) == v for k, v in preferences.items()), "One or more preferences did not persist")
        imported = json.loads(values.get("vocab_v2_hexwords", '{"terms":[]}'))["terms"]
        actual = {item["term"].casefold(): set(item["soundsLike"]) for item in imported}
        for entry in payload["vocabulary"]:
            term = (entry if isinstance(entry, str) else entry["term"]).strip().casefold()
            require(term in actual, "Vocabulary term lost during import")
            if isinstance(entry, dict):
                for alias in entry["sounds_like"]:
                    require(alias.strip() in actual[term] or alias.strip().casefold() == term, "Alias lost during import")
        rules = payload["dictation_processing"]["default_mode"]["replacements"]
        lines = set(values.get("replacements", "").splitlines())
        for rule in rules:
            # Conservative audit for literal phrases. Fail closed if escaping or
            # normalisation requires manual reconciliation.
            expected = rule["matched_phrase"] + "=>" + rule["output"].strip()
            require(expected in lines, "Explicit replacement needs reconciliation")
        require(not any(k in values for k in ("model_path", "hotkey", "default_transform", "commands_enabled")),
                "Unexpected personalisation side effect")
        require(all(p.is_file() and not p.is_symlink() and not p.stat().st_mode & 0o077 for p in target.iterdir()),
                "Unexpected output permissions")
        require(not os.path.lexists(profile), "Profile appeared while preparing")
        target.rename(profile)
        print("Verified profile", len(imported), "terms,", sum(map(len, actual.values())), "aliases,",
              len(rules), "explicit replacements,", len(preferences), "preferences")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--rust", type=Path, action="append", required=True, help="preferred source first")
    parser.add_argument("--keep-recordings", action="store_true")
    parser.add_argument("--sync", action="store_true", help="requires a private library-sources.json for ongoing sync")
    try:
        prepare(parser.parse_args())
    except Exception as error:
        raise SystemExit("Preparation failed safely at step " + str(last_line(error)) + " (" + type(error).__name__ + ")") from None


def last_line(error):
    trace = error.__traceback__
    while trace.tb_next and trace.tb_next.tb_frame.f_code.co_filename == __file__:
        trace = trace.tb_next
    return trace.tb_lineno


if __name__ == "__main__":
    main()
