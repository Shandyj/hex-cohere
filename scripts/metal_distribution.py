"""Explicit, opt-in Apple distribution path. The personal build never enters here."""
import json
import os
from pathlib import Path
import re
import subprocess

from metal_inputs import ROOT, require

AUTHORITY = "Developer ID Application"


def revision():
    def git(*args):
        return subprocess.check_output(["/usr/bin/git", "--no-replace-objects", "-c", "core.fsmonitor=false",
                                        "-c", "core.hooksPath=/dev/null", *args], cwd=ROOT,
                                       stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).decode().strip()
    require(not git("status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"),
            "Distribution needs a clean, reviewed source commit")
    return git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")


class Distribution:
    def __init__(self, plist, profile, signing_home):
        require(profile and re.fullmatch(r"[A-Za-z0-9_. -]{1,96}", profile), "Name a saved notary profile")
        path = ROOT / "release/blood-publisher/trust.json"
        require(path.is_file() and not path.is_symlink(), "Missing reviewed Blood distribution trust anchors")
        trust = json.loads(path.read_bytes())
        self.team = trust["team"]
        key = trust["public_key"]
        require(set(trust) == {"team", "public_key", "first_build"}
                and re.fullmatch("[A-Z0-9]{10}", self.team) and re.fullmatch("[a-f0-9]{64}", key)
                and key != "0"*64 and type(trust["first_build"]) is int
                and 0 < trust["first_build"] <= int(plist["CFBundleVersion"]) <= 2**31-1,
                "Check the approved team, dedicated update key and build floor")
        self.source, tree = revision()
        self.plist = dict(plist, HexMetalChannel="blood-beta", HexMetalUpdateKey=key,
                          HexMetalSource=self.source, HexMetalTree=tree)
        self.profile = profile
        self.env = dict(HOME=signing_home, PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                        TMPDIR=os.environ.get("TMPDIR", "/tmp"), LC_ALL="en_US.UTF-8")

    def verify(self, info):
        require(b"Timestamp=" in info and ("TeamIdentifier=" + self.team + "\n").encode() in info,
                "Distribution requires the reviewed team and a secure timestamp")

    def notarize(self, upload, target):
        # No identity fallback, credentials in arguments, or automatic
        # submission during local builds. Keep service responses private.
        require(revision() == (self.source, self.plist["HexMetalTree"]), "Distribution source changed")
        def apple(*args):
            result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, env=self.env)
            require(result.returncode == 0, "Apple distribution step failed. Check notarisation or signing access")
            return result.stdout
        response = apple("/usr/bin/xcrun", "notarytool", "submit", upload, "--keychain-profile",
                         self.profile, "--wait", "--output-format", "json")
        require(json.loads(response)["status"] == "Accepted", "Apple has not accepted this distribution")
        apple("/usr/bin/xcrun", "stapler", "staple", target)
        apple("/usr/bin/xcrun", "stapler", "validate", target)
        kind = ("open", "--context", "context:primary-signature") if Path(target).suffix == ".dmg" else ("execute",)
        apple("/usr/sbin/spctl", "--assess", "--type", *kind, target)
