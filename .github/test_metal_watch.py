"""Run with python3 -B .github/test_metal_watch.py. No network or credentials."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import metal_watch as watch


class MonitorTest(unittest.TestCase):
    def test_calendar(self):
        first = dt.date(2027, 1, 31)
        self.assertFalse(watch.due(first.isoformat(), dt.date(2027, 2, 1)))
        self.assertTrue(watch.due(first.isoformat(), dt.date(2027, 2, 2)))
        self.assertTrue(watch.due(first.isoformat(), dt.date(2027, 2, 5)))

    def test_rules(self):
        for path in ('src/transcription.rs', 'src/transcription/engine/slot.rs',
                     'src/dictation/cleanup/stage.rs', 'Cargo.lock', 'scripts/build-app.sh',
                     'src/meeting.rs', 'src/audio/system_idle.rs', 'src/rune_ui/picker.rs'):
            self.assertRegex(path, watch.HEX)
        for path in ('site/src/labs.ts', 'android/App.kt', 'ios/keyboard.swift', 'docs/README.md'):
            self.assertNotRegex(path, watch.HEX)
        for path in ('Sources/CohereMetal/Kernels.metal', 'Sources/CohereMetal/Engine.swift',
                     'Package.swift', 'tools/export.py'):
            self.assertRegex(path, watch.METAL)
        self.assertNotRegex('README.md', watch.METAL)

    def test_transient_changes(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                return watch.cmd("git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                                 *args, cwd=repo)
            git("init", "-q")
            git("commit", "--allow-empty", "-qm", "initial")
            before = git("rev-parse", "HEAD")
            (Path(repo) / "Cargo.lock").write_text("change")
            git("add", "Cargo.lock")
            git("commit", "-qm", "change")
            git("revert", "--no-edit", "HEAD")
            after = git("rev-parse", "HEAD")
            self.assertEqual(watch.changed(repo, "hex", before, after), ["Cargo.lock"])
            self.assertTrue(watch.changed(repo, "hex", after, before))

    def test_stable_and_replay(self):
        new = dict(watch.BASELINE, stable="v3.9.0")
        reasons = watch.scan(watch.BASELINE, new)
        self.assertEqual(reasons, ["stable"])
        self.assertEqual(watch.payload(watch.BASELINE, new, reasons),
                         watch.payload(watch.BASELINE, new, reasons))

    def test_delivery_failure_preserves_checkpoint(self):
        new = dict(watch.BASELINE, stable="v3.9.0")
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "GITHUB_OUTPUT": "outputs", "GITHUB_STEP_SUMMARY": "summary",
            "GITHUB_EVENT_NAME": "workflow_dispatch", "TEST_DELIVERY": "false",
        }):
            here = Path.cwd()
            try:
                os.chdir(d)
                checkpoint = Path("metal-watch-state.json")
                with patch.object(watch, "snapshot", return_value=new), patch.object(watch, "deliver") as send:
                    send.side_effect = RuntimeError("offline")
                    with self.assertRaises(RuntimeError):
                        watch.main()
                    self.assertFalse(checkpoint.exists())
                    send.side_effect = None
                    watch.main()
                    self.assertEqual(json.loads(checkpoint.read_text())["heads"], new)
                    watch.main()
                    self.assertEqual(send.call_count, 2)
                    self.assertIn("No relevant changes", Path("summary").read_text())
            finally:
                os.chdir(here)


if __name__ == "__main__":
    unittest.main()
