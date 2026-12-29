"""Synthetic owner publication with an isolated transport and no secret or network."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import channel as c
import on_device as local
from test_publisher import pins, framed


class Local(unittest.TestCase):
    def test_isolated_promotion(self):
        for failure in (None, "draft", "public", "latest"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                p = pins()
                root = Path(tmp)
                for ext, data in (("zip", b"z11"), ("dmg", b"d11")):
                    (root / c.name(p, ext)).write_bytes(data)
                (root / "private.txt").write_text("not a release asset")
                pointer = framed(c.manifest(p))
                events = []

                def api(path, method="GET", **params):
                    if path == "releases/latest":
                        return dict(id=2 if events and failure == "latest" else 1)
                    self.assertIn((path, method), (("releases", "POST"), ("releases/15", "PATCH")))
                    self.assertIs(params["prerelease"], True)
                    self.assertEqual(params["make_latest"], "false")
                    self.assertEqual(params["target_commitish"], p["source"])
                    self.assertEqual(params["tag_name"], c.tag(p))
                    self.assertIn("not notarised", params["body"])
                    self.assertIn("Test note", params["body"])
                    self.assertIn("Check for Updates…", params["body"])
                    self.assertIn("Restart to Update…", params["body"])
                    self.assertIn("For a first install or a private build", params["body"])
                    events.append(method)
                    return dict(params, id=15, assets=[], author=dict(login=local.gh.OWNER))

                def upload(*args):
                    self.assertEqual(args[:3], ("release", "upload", c.tag(p)))
                    self.assertEqual(args[-2:], ("--repo", c.REPO))
                    paths = {path.name: path.read_bytes() for path in args[3:-2]}
                    self.assertEqual(set(paths), {c.POINTER, "SHA256SUMS", local.PUB,
                                                  c.name(p, "dmg"), c.name(p, "zip")})
                    self.assertEqual(paths[c.POINTER], pointer)
                    events.append("upload")

                def verify(_p, rid, files, published):
                    event = "public" if published else "draft"
                    events.append(event)
                    if failure == event:
                        raise ValueError("changed")
                    return {"id": rid}

                with patch.object(c, "read_pointer", return_value=c.parse(c.manifest(p))), \
                     patch.object(local.gh, "api", side_effect=api), patch.object(local.gh, "gate"), \
                     patch.object(local.gh, "gh", side_effect=upload), \
                     patch.object(local, "verify_remote", side_effect=verify), \
                     patch.object(local.gh, "advance") as advance:
                    if failure:
                        with self.assertRaises(ValueError):
                            local.publish(p, "Test note", root, pointer)
                        advance.assert_not_called()
                    else:
                        local.publish(p, "Test note", root, pointer)
                        advance.assert_called_once_with(p, pointer, owner=True)
                        self.assertEqual(events, ["POST", "upload", "draft", "PATCH", "public"])

    def test_tamper_before_upload(self):
        p = pins()
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            (assets / c.name(p, "zip")).write_bytes(b"bad")
            with patch.object(c, "read_pointer", return_value=c.parse(c.manifest(p))), \
                 patch.object(local.gh, "gh", side_effect=AssertionError("network")), self.assertRaises(ValueError):
                local.publish(p, "Test", assets, framed(c.manifest(p)))


if __name__ == "__main__":
    unittest.main()
