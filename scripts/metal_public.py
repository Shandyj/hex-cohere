"""Non-notarised Hex Metal channel. No Keychain, Apple team, identity fallback or upload."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from metal_inputs import ROOT, require, sha
from metal_distribution import revision

PUBLISHER = ROOT / "release/blood-publisher"
PUBLIC_KEY = PUBLISHER / "blood-beta.pub"
SIGNER = ROOT / ".toolchain/hex-metal-codesign-0.29.0/rcodesign"
SIGNER_HASH = "75ef370d4de9fc99d8b26a168bed9c256da8364d8b9fdb2be762ab42fc6a9978"
ISSUER = "Hex Metal Blood Releases"


class BloodRelease:
    def __init__(self, metadata, source, folder):
        self.local, tree = revision()
        require(re.fullmatch("[a-f0-9]{40}", source) and source != self.local,
                "Use the separate public source snapshot")
        public_tree = subprocess.check_output(["/usr/bin/git", "--no-replace-objects", "rev-parse",
                                                source + "^{tree}"], cwd=ROOT).decode().strip()
        require(tree == public_tree, "Public source differs from the reviewed local build")
        self.source = source
        policy = json.loads((PUBLISHER / "blood-identity.json").read_bytes())
        self.pin = policy["certificate_sha256"]
        self.leaf = policy["requirement_sha1"]
        self.folder = folder
        require(folder and folder.is_absolute() and folder.resolve() == folder and ROOT not in folder.parents
                and folder != ROOT and folder.is_dir() and folder.stat().st_uid == os.getuid()
                and not folder.stat().st_mode & 0o077, "Expected an owner-only external identity folder")
        for name in ("app.crt", "app.pem"):
            file = folder / name
            info = file.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and info.st_nlink == 1 and not info.st_mode & 0o077, "Unsafe signing material")
        require(SIGNER.resolve() == SIGNER and sha(SIGNER) == SIGNER_HASH, "Install the pinned rcodesign")
        key = PUBLIC_KEY.read_text().strip()
        require(re.fullmatch("[0-9a-f]{64}", key) and key != "0"*64
                and int(metadata["CFBundleVersion"]) >= policy["first_build"], "Invalid release key or floor")
        der = subprocess.check_output(["/usr/bin/openssl", "x509", "-in", folder / "app.crt", "-outform", "DER"])
        require(hashlib.sha256(der).hexdigest() == self.pin and hashlib.sha1(der).hexdigest() == self.leaf,
                "Wrong Hex Metal app certificate")
        self.plist = dict(metadata, HexMetalChannel="blood-beta", HexMetalUpdateKey=key,
                          HexMetalSource=source, HexMetalTree=tree, HexMetalSigner="hex-metal-v1")

    def sign(self, path, identifiers=None, entitlements=None):
        require(revision() == (self.local, self.plist["HexMetalTree"]), "Checkout changed before signing")
        args = [SIGNER, "--config-file", "/dev/null", "sign", "--timestamp-url", "none",
                "--pem-file", self.folder / "app.pem", "--pem-file", self.folder / "app.crt"]
        if identifiers:
            args.extend(["--code-signature-flags", "runtime", "--entitlements-xml-file", entitlements])
            for rel, identifier in identifiers.items():
                args.extend(["--binary-identifier", f"{rel}:{identifier}",
                             "--code-signature-flags", f"{rel}:runtime"])
        result = subprocess.run([*args, path], stdin=subprocess.DEVNULL, capture_output=True, umask=0o022,
                                env={"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"],
                                     "TMPDIR": os.environ.get("TMPDIR", "/tmp")}, timeout=90)
        require(result.returncode == 0, "Dedicated Hex Metal signing failed")

    def verify(self, run, path, identifier=None):
        run("codesign", "--verify", "--strict", f'-R=certificate leaf = H"{self.leaf}"', path)
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "leaf"
            run("codesign", "-d", "--extract-certificates=" + str(prefix), path)
            require(len(list(Path(tmp).iterdir())) == 1 and sha(Path(tmp) / "leaf0") == self.pin,
                    "Unexpected app certificate or chain")
        info = run("codesign", "-dvv", path, details=True)
        require(("Authority=" + ISSUER + "\n").encode() in info and b"Signature=adhoc" not in info
                and (not identifier or (b"(runtime)" in info and f"Identifier={identifier}\n".encode() in info)),
                "Unexpected signing identity or runtime flags")
