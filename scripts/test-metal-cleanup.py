"""Synthetic release stages only. Do not point these tests at a real package."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("cleanup", Path(__file__).with_name("clean-metal-stage.py"))
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


class Stage(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        base = Path(root.name).resolve()
        self.stage = base / "stage"
        self.out = base / "packages"
        self.out.mkdir()
        kernels = self.stage / "CohereMetalKernels"
        kernels.mkdir(parents=True)
        for filename in (*cleanup.CODE, cleanup.LICENSE):
            (self.stage / filename).write_text(filename)
        for filename in cleanup.KERNELS:
            (kernels / filename).write_text(filename)
        self.bin = self.stage / cleanup.CODE[0]
        self.other = base / "unrelated"
        self.other.write_text("keep")
        self.patch("BUILD", self.stage)
        self.patch("outputs", lambda p: {self.bin.name: cleanup.sha(self.bin)})
        build = dict(binaries=cleanup.outputs(self.stage))
        (self.stage / cleanup.RECEIPT).write_text(json.dumps(build))
        app = dict(version="4.0.0-beta.18.3", bundle="com.shandyj.hex-metal.blood", strict_deep=True)
        receipt = self.out / "verification.json"
        receipt.write_text(json.dumps(dict(app, build=build)))
        checks = {}
        for ext in ("zip", "dmg"):
            name = f"Hex-Metal-{app['version']}-arm64.{ext}"
            (self.out / name).write_text(name)
            checks[name] = hashlib.sha256(name.encode()).hexdigest()
        (self.out / "SHA256SUMS").write_text("".join(f"{v}  {k}\n" for k, v in checks.items()))
        (self.out / "archive-verification.json").write_text(json.dumps(dict(app,
            sha256=checks, bundle_receipt_sha256=cleanup.sha(receipt),
            zip_extracted=True, dmg_readonly=True, dmg_detached=True)))

    def patch(self, name, value):
        change = patch.object(cleanup, name, value)
        change.start()
        self.addCleanup(change.stop)

    def test_verified_stage_only(self):
        cleanup.clean(self.out)
        self.assertTrue(self.bin.exists())
        cleanup.clean(self.out, apply=True)
        self.assertFalse(self.stage.exists())
        self.assertEqual(len(list(self.out.iterdir())), 5)
        self.assertEqual(self.other.read_text(), "keep")

    def rejected(self):
        with self.assertRaises(SystemExit):
            cleanup.clean(self.out, apply=True)
        self.assertTrue(self.bin.exists())
        self.assertEqual(self.other.read_text(), "keep")

    def test_changed_archive(self):
        next(self.out.glob("*.dmg")).write_text("other")
        self.rejected()

    def test_interrupted_or_new_stage(self):
        self.bin.write_text("other")
        self.rejected()

    def test_unknown_files(self):
        (self.stage / "unexpected").touch()
        self.rejected()

    def test_link(self):
        self.bin.unlink()
        self.bin.symlink_to(self.other)
        self.rejected()


if __name__ == "__main__":
    unittest.main()
