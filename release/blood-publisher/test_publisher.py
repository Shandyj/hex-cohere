"""Synthetic, offline tests. No credentials, checkout, asset inputs or Mac tools."""
from argparse import Namespace
from pathlib import Path
import plistlib
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import candidate
import channel as c
import github as gh
import preflight as mac

TEAM = "T" * 10
PUBLIC = "1" * 64
POLICY = dict(team=TEAM, public_key=PUBLIC, first_build=10)
PREVIOUS = "a" * 40
SIGNATURE = "cd" * 64


def pins(build=11):
    return dict(approved=True, channel=c.CHANNEL, source=f"{build:02d}" * 20, tree=f"{build+1:02d}" * 20,
                version=f"4.0.0-beta.16.{build}", build=build, team=TEAM, public_key=PUBLIC,
                previous=None if build == 10 else PREVIOUS, release_id=321,
                zip=dict(id=231, size=3, sha256=c.sha(f"z{build}".encode())),
                dmg=dict(id=232, size=3, sha256=c.sha(f"d{build}".encode())))


def framed(body):
    return SIGNATURE.encode() + b"\n" + body


def draft(p):
    assets = [dict(name=c.name(p, ext), state="uploaded", id=p[ext]["id"], size=3,
                   digest="sha256:" + p[ext]["sha256"], uploader={"login": gh.OWNER})
              for ext in ("zip", "dmg")]
    return dict(id=321, draft=True, prerelease=True, author={"login": gh.OWNER},
                target_commitish=p["source"], tag_name=c.tag(p), assets=assets)


def ref(name, oid):
    return {"ref": "refs/" + name, "object": {"type": "commit", "sha": oid}}


class Contract(unittest.TestCase):
    def test_candidate_is_never_approved(self):
        p = pins()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for ext, raw in (("zip", b"z11"), ("dmg", b"d11")):
                (folder / c.name(p, ext)).write_bytes(raw)
            (folder / "SHA256SUMS").write_bytes(c.sums(p))
            args = Namespace(command="pin", version=p["version"], build=p["build"], previous=PREVIOUS,
                             source_dir=folder, assets=folder, release_id=321, zip_id=231, dmg_id=232)
            with patch.object(candidate, "trust", return_value=POLICY), \
                 patch.object(candidate, "revision", return_value=(p["source"], p["tree"])), \
                 patch.object(candidate, "preflight") as verify, patch("builtins.print") as output:
                candidate.candidate(args)
                verify.assert_called_once()
                review = c.parse(output.call_args.args[0].encode())
                self.assertEqual(review, dict(p, approved=False))
                with self.assertRaises(ValueError):
                    c.validate(review, POLICY)
                verify.side_effect = ValueError("no staple")
                with self.assertRaisesRegex(ValueError, "no staple"):
                    candidate.candidate(args)
                output.assert_called_once()

    def test_closed_policy(self):
        c.validate(pins(), POLICY)
        c.validate(pins(10), POLICY)
        for changes in [dict(approved=False), dict(approved=1), dict(team="U" * 10),
                        dict(public_key="2" * 64), dict(previous=None), dict(build=True),
                        dict(source="a" * 12), dict(tree="A" * 40), dict(release_id=0),
                        dict(channel="cohere-dev"), dict(url="other"), dict(version="../escape"),
                        dict(zip=pins()["dmg"]), dict(dmg=dict(pins()["dmg"], size=2**32))]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                c.validate(dict(pins(), **changes), POLICY)
        with self.assertRaises(ValueError):
            c.validate(dict(pins(10), previous=PREVIOUS), POLICY)
        with self.assertRaises(ValueError):
            c.parse(b'{"build":1,"build":2}')

    def test_framing_and_canonical_bytes(self):
        p = pins()
        raw = c.manifest(p)
        self.assertTrue(raw.startswith(b'{"format":"com.shandyj.hex-metal.blood.arm64.v1",'
                                       b'"channel":"blood-beta","build":11,"tag":"blood-beta-11-111111111111",'))
        self.assertEqual(raw[-2:], b"}\n")
        with patch.object(c, "verify_signature") as verifier:
            self.assertEqual(c.read_pointer(framed(raw), PUBLIC), c.parse(raw))
            verifier.assert_called_once_with(PUBLIC, raw, bytes.fromhex(SIGNATURE))
            for data in [raw, framed(raw[:-1]), framed(raw + b"\n"), framed(raw).upper(),
                         framed(raw.replace(b'"build":11', b'"build":true')),
                         framed(raw.replace(b'"blood-beta"', b'"cohere-dev"')),
                         framed(raw.replace(b'blood-beta-11-', b'blood-beta-12-')),
                         framed(raw.replace(b'arm64.v1', b'arm64.v2')),
                         framed(raw.replace(b'{"format"', b'{"extra":1,"format"'))]:
                with self.subTest(data=data), self.assertRaises(ValueError):
                    c.read_pointer(data, PUBLIC)
        with patch.object(c, "verify_signature", side_effect=ValueError("signature")):
            with self.assertRaisesRegex(ValueError, "signature"):
                c.read_pointer(framed(raw), PUBLIC)

    def test_monotonic_build_and_version(self):
        old = c.parse(c.manifest(pins(10)))
        c.check_newer(pins(), old)
        for candidate in [pins(10), dict(pins(), build=9), dict(pins(), version="4.0.0-beta.16.9"),
                          dict(pins(), source=old["source"]), dict(pins(), dmg=pins(10)["dmg"])]:
            with self.assertRaises(ValueError):
                c.check_newer(candidate, old)

    def test_both_bytes_and_lengths(self):
        p = pins()
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / c.name(p, ext) for ext in ("zip", "dmg")]
            for path, value in zip(paths, (b"z11", b"d11")):
                path.write_bytes(value)
            c.verify_files(p, Path(tmp))
            for path in paths:
                value = path.read_bytes()
                for bad in (b"bad", value + b"x"):
                    path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        c.verify_files(p, Path(tmp))
                path.write_bytes(value)


class Apple(unittest.TestCase):
    def test_every_native_helper_is_mandatory(self):
        helpers = ["hex-library", "hex-rust-view", "hex-update"]
        for helper in helpers:
            self.assertEqual(mac.CODE["Contents/MacOS/" + helper], c.BUNDLE + "." + helper)
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / c.APP
            for item in [*mac.CODE, mac.INFO, "Contents/_CodeSignature/CodeResources"]:
                path = app / item
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"synthetic")
                path.chmod(0o755 if item in mac.CODE else 0o644)
            for path in app.rglob("*"):
                if path.is_dir():
                    path.chmod(0o755)
            mac.inventory(app)
            for helper in helpers:
                path = app / "Contents/MacOS" / helper
                path.chmod(0o644)
                with self.assertRaises(ValueError):
                    mac.inventory(app)
                path.unlink()
                with self.assertRaises(ValueError):
                    mac.inventory(app)
                path.write_bytes(b"synthetic")
                path.chmod(0o755)
            with patch.object(mac, "signed") as signed, patch.object(mac, "check_info"), \
                 patch.object(mac.plistlib, "loads", side_effect=[{}, mac.ENTITLEMENTS]), \
                 patch.object(mac, "run", return_value=b"arm64"):
                mac.verify_app(app, pins())
                for relative, identifier in mac.CODE.items():
                    signed.assert_any_call(app / relative, TEAM, identifier)
                signed.assert_any_call(app, TEAM, c.BUNDLE)

    def test_local_build_identity_rejected(self):
        p = pins()
        info = dict(CFBundleName="Hex Metal", CFBundleDisplayName="Hex Metal", CFBundlePackageType="APPL",
                    CFBundleIdentifier=c.BUNDLE, CFBundleExecutable="blood-hex", CFBundleVersion="11",
                    CFBundleShortVersionString=p["version"], HexMetalChannel=c.CHANNEL,
                    HexMetalUpdateKey=PUBLIC, HexMetalSource=p["source"], HexMetalTree=p["tree"])
        mac.check_info(info, p)
        for key in info:
            with self.subTest(field=key), self.assertRaises(ValueError):
                mac.check_info(dict(info, **{key: "private"}), p)
        with self.assertRaises(ValueError):
            mac.check_info({k: v for k, v in info.items() if not k.startswith("HexMetal")}, p)

    def test_reject_development_and_adhoc(self):
        good = (f"Authority=Developer ID Application: Synthetic\nTeamIdentifier={TEAM}\n"
                "Timestamp=synthetic\nflags=0x10000(runtime)\n").encode()
        with patch.object(mac, "run", side_effect=[b"", good]) as run:
            mac.signed(Path("app"), TEAM, c.BUNDLE)
            requirement = run.call_args_list[0].args[3]
            self.assertIn("1.2.840.113635.100.6.1.13", requirement)
            self.assertIn(TEAM, requirement)
        for wrong in [good.replace(b"Developer ID Application", b"Apple Development"),
                      good.replace(b"Timestamp=", b"Time="), good.replace(b"(runtime)", b""),
                      good.replace(TEAM.encode(), b"X" * 10), good + b"Signature=adhoc\n"]:
            with patch.object(mac, "run", side_effect=[b"", wrong]), self.assertRaises(ValueError):
                mac.signed(Path("app"), TEAM, c.BUNDLE)

    def test_archive_shape(self):
        regular = stat.S_IFREG | 0o644
        for relative, mode in [(mac.INFO, regular), ("../outside", regular),
                               ("Contents/Link", stat.S_IFLNK | 0o755),
                               ("Contents/Tool", stat.S_IFREG | 0o755), ("Contents/.hidden", regular)]:
            with self.subTest(path=relative), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                item = zipfile.ZipInfo(c.APP + "/" + relative)
                item.create_system = 3
                item.external_attr = mode << 16
                with zipfile.ZipFile(base / "input.zip", "w") as archive:
                    archive.writestr(item, plistlib.dumps({"test": True}))
                if relative == mac.INFO:
                    app = mac.unpack(base / "input.zip", base / "out")
                    self.assertTrue((app / mac.INFO).is_file())
                else:
                    with self.assertRaises(ValueError):
                        mac.unpack(base / "input.zip", base / "out")


class Github(unittest.TestCase):
    def setUp(self):
        # In addition to individual API stubs, fail closed on any unstubbed call.
        transport = patch.object(gh, "gh", side_effect=AssertionError("unexpected transport"))
        transport.start()
        self.addCleanup(transport.stop)

    def test_dispatch(self):
        env = dict(GITHUB_REPOSITORY=c.REPO, GITHUB_REF=gh.BRANCH, GITHUB_EVENT_NAME="workflow_dispatch",
                   GITHUB_RUN_ATTEMPT="1", GITHUB_ACTOR=gh.OWNER, GITHUB_TRIGGERING_ACTOR=gh.OWNER,
                   GITHUB_SHA="e" * 40, GITHUB_WORKFLOW_REF=c.REPO + "/.github/workflows/blood-beta.yml@" + gh.BRANCH)
        with patch.object(gh, "os") as host:
            host.environ = env
            gh.context()
            for key in env:
                host.environ = dict(env, **{key: "other"})
                with self.subTest(key=key), self.assertRaises(ValueError):
                    gh.context()

    def test_exact_branch_allows_the_feed_as_sibling(self):
        with patch.object(gh, "api", return_value=[ref("heads/blood", "1" * 40),
                                                   ref("heads/blood-beta-feed", "2" * 40)]):
            self.assertEqual(gh.exact_ref("heads/blood"), "1" * 40)

    def test_dispatch_head_tree_and_signing_key_are_independent(self):
        p = pins()
        trusted = "c" * 40
        heads = {"heads/cohere-dev": trusted, "heads/blood": p["source"]}
        metadata = {"": dict(default_branch=c.DEFAULT, full_name=c.REPO, visibility="public"),
                    "contents/src/updater/cohere.pub?ref=" + trusted:
                        dict(content=gh.base64.b64encode(b"9" * 64).decode())}
        with patch.object(gh, "os") as host, patch.object(gh, "api", side_effect=metadata.__getitem__), \
             patch.object(gh, "exact_ref", side_effect=heads.__getitem__), patch.object(gh, "history"), \
             patch.object(gh, "source_tree", return_value=p["tree"]):
            host.environ = {"GITHUB_SHA": trusted}
            gh.gate(p)
            for key, wrong in [("source", "d" * 40), ("tree", "e" * 40), ("public_key", "9" * 64)]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    gh.gate(dict(p, **{key: wrong}))
            heads["heads/cohere-dev"] = "f" * 40
            with self.assertRaises(ValueError):
                gh.gate(p)

    def test_wrong_release_or_asset(self):
        p = pins()
        with patch.object(gh, "api", return_value=draft(p)) as api:
            gh.release_assets(p)
            for key, bad in [("draft", False), ("prerelease", False), ("author", {"login": "other"}),
                             ("tag_name", "cohere-dev"), ("target_commitish", "blood")]:
                api.return_value = dict(draft(p), **{key: bad})
                with self.assertRaises(ValueError):
                    gh.release_assets(p)
            for key, bad in [("id", 19), ("digest", "sha256:" + "0" * 64), ("size", 1),
                             ("state", "new"), ("name", "extra"), ("uploader", {"login": "other"})]:
                api.return_value = draft(p)
                api.return_value["assets"][0][key] = bad
                with self.assertRaises(ValueError):
                    gh.release_assets(p)
            api.return_value = dict(draft(p), draft=False, immutable=False)
            with self.assertRaises(ValueError):
                gh.release_assets(p, published=True)

    def test_replay_and_concurrent_head(self):
        old, p = pins(10), pins()
        tags = [ref("tags/" + c.tag(old), old["source"])]
        with patch.object(gh, "exact_ref", return_value=PREVIOUS) as head, \
             patch.object(gh, "feed_at", return_value=c.parse(c.manifest(old))), \
             patch.object(gh, "source_tree", return_value=old["tree"]), \
             patch.object(gh, "api", side_effect=lambda path: tags if path.startswith("git/") else
                          dict(status="ahead", ahead_by=1, behind_by=0)):
            gh.history(p, False)
            tags.append(ref("tags/" + c.tag(p), p["source"]))
            with self.assertRaises(ValueError):
                gh.history(p, False)
            gh.history(p, True)
            head.return_value = "b" * 40
            with self.assertRaises(ValueError):
                gh.history(p, True)
            head.return_value = None
            with self.assertRaises(ValueError):
                gh.history(old, False)

    def test_non_force_pointer_and_initial_creation(self):
        for p in [pins(), pins(10)]:
            new = "b" * 40
            parents = [] if not p["previous"] else [{"sha": PREVIOUS}]
            with patch.object(gh, "api", side_effect=[{"sha": "c" * 40}, {"sha": new, "parents": parents}, {}]) as api, \
                 patch.object(gh, "feed_at", return_value=c.parse(c.manifest(p))), \
                 patch.object(gh, "gate") as gate, patch.object(gh, "exact_ref", return_value=new):
                gh.advance(p, framed(c.manifest(p)))
                gate.assert_called_once_with(p, published=True)
                if parents:
                    api.assert_called_with("git/refs/heads/blood-beta-feed", "PATCH", sha=new, force=False)
                else:
                    api.assert_called_with("git/refs", "POST", ref="refs/heads/blood-beta-feed", sha=new)

    def test_public_readback_before_feed(self):
        p = pins()
        for fail in [True, False]:
            calls = []
            def readback(*args, published=False):
                calls.append("public" if published else "draft")
                if fail and published:
                    raise ValueError("corrupt public bytes")
            with patch.object(gh, "read_pointer"), patch.object(gh, "gate"), \
                 patch.object(gh, "release_assets"), patch.object(gh, "download", side_effect=readback), \
                 patch.object(gh, "gh", return_value=b""), patch.object(gh, "advance") as advance, \
                 patch.object(gh, "api", return_value=dict(id=321, prerelease=True, draft=False)) as api:
                if fail:
                    with self.assertRaisesRegex(ValueError, "corrupt"):
                        gh.publish(p, SIGNATURE)
                    advance.assert_not_called()
                else:
                    gh.publish(p, SIGNATURE)
                    advance.assert_called_once_with(p, framed(c.manifest(p)))
                self.assertEqual(calls, ["draft", "draft", "public"])
                self.assertEqual(api.call_args.args, ("releases/321", "PATCH"))
                self.assertEqual(api.call_args.kwargs["make_latest"], "false")
                self.assertIs(api.call_args.kwargs["prerelease"], True)


if __name__ == "__main__":
    unittest.main()
