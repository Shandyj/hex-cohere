"""Owner Mac only. Publish one verified Blood prerelease, then a signed feed."""
import argparse
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile

import channel as c
import github as gh
import preflight as mac
from channel import require

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from metal_inputs import release_notes
from metal_public import BloodRelease, ISSUER, PUBLIC_KEY

PUB = PUBLIC_KEY.name
OPENSSL = "/opt/homebrew/opt/openssl@3/bin/openssl"


def local_input(assets, source, keys):
    require(assets.is_absolute() and assets.resolve() == assets and assets.is_dir()
            and assets.stat().st_uid == os.getuid() and not assets.stat().st_mode & 0o077,
            "Use the private, verified output directory")
    info = plistlib.loads((ROOT / "scripts/hex-metal/Info.plist").read_bytes())
    signer = BloodRelease(info, source, keys)
    p = dict(channel=c.CHANNEL, source=source, tree=signer.plist["HexMetalTree"],
             version=info["CFBundleShortVersionString"], build=int(info["CFBundleVersion"]),
             public_key=signer.plist["HexMetalUpdateKey"])
    c.identity(p)
    notes = release_notes((ROOT / "src/release_notes.blood").read_text(), p["version"], str(p["build"]))
    receipt = assets / "verification.json"
    app = c.parse(receipt.read_bytes())
    report = c.parse((assets / "archive-verification.json").read_bytes())
    require(app["private"] is False and app["notarised"] is False and app["strict_deep"] is True
            and app["hardened_runtime"] is True and app["signing"] == report["signing"] == ISSUER
            and app["build"]["checkout_head"] == signer.local and app["sequence"] == str(p["build"])
            and app["version"] == report["version"] == p["version"] and app["bundle"] == report["bundle"] == c.BUNDLE
            and report["bundle_receipt_sha256"] == c.digest(receipt) and report["private"] is False
            and all(report[k] is True for k in ("zip_extracted", "dmg_readonly", "dmg_detached", "strict_deep")),
            "Refusing personal or unverified packages")
    for ext in ("zip", "dmg"):
        file = assets / c.name(p, ext)
        size = file.stat().st_size
        require(0 < size <= c.MAX_PACKAGE and file.stat().st_nlink == 1, "Invalid release package")
        p[ext] = dict(size=size, sha256=c.digest(file))
        require(report["sha256"][file.name] == p[ext]["sha256"], "Archive changed since verification")
    require((assets / "SHA256SUMS").read_bytes() == c.sums(p), "Wrong archive checksums")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = mac.unpack(assets / c.name(p, "zip"), Path(tmp))
        verify_app(bundle, signer, p, app, notes)
        image = assets / c.name(p, "dmg")
        signer.verify(mac.run, image)
        mac.run("hdiutil", "verify", image)
        mac.compare_image(image, app["files"], lambda path: verify_app(path, signer, p, app, notes))
    c.verify_files(p, assets)
    return p, notes


def verify_app(bundle, signer, p, receipt, notes):
    files = {k: v for k, v in mac.inventory(bundle).items() if v is not None}
    require(files == receipt["files"] and plistlib.loads((bundle / mac.INFO).read_bytes()) == signer.plist
            and (bundle / "Contents/Resources" / PUB).read_bytes() == PUBLIC_KEY.read_bytes()
            and notes.encode() in (bundle / "Contents/MacOS" / c.EXE).read_bytes(), "Wrong app contents")
    for relative, identifier in mac.CODE.items():
        path = bundle / relative
        require(mac.run("lipo", "-archs", path).strip() == b"arm64", "Unexpected architecture")
        signer.verify(mac.run, path, identifier)
    signer.verify(mac.run, bundle, c.BUNDLE)
    mac.run("codesign", "--verify", "--deep", "--strict", bundle)
    sealed = plistlib.loads(mac.run("codesign", "-d", "--entitlements", "-", "--xml", bundle))
    require(sealed == mac.ENTITLEMENTS, "Unexpected entitlements")
    return files


def signed_pointer(p, keys):
    key = keys / "blood-beta-ed25519.pem"
    info = key.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600, "Unsafe manifest signing key")
    body = c.manifest(p)
    with tempfile.TemporaryDirectory() as tmp:
        msg = Path(tmp) / "manifest.json"
        msg.write_bytes(body)
        signature = subprocess.run([OPENSSL, "pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", msg],
                                   stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=10).stdout
    pointer = signature.hex().encode("ascii") + b"\n" + body
    require(c.read_pointer(pointer, p["public_key"]) == c.parse(body), "Signed manifest mismatch")
    return pointer


def bind(p):
    require(c.parse(gh.gh("api", "user"))["login"] == gh.OWNER, "Only the owner can publish")
    os.environ["GITHUB_SHA"] = gh.exact_ref("heads/" + c.DEFAULT)
    p["previous"] = gh.exact_ref("heads/" + c.FEED)
    first = c.parse((c.ROOT / "blood-identity.json").read_bytes())["first_build"]
    require((p["build"] == first and p["previous"] is None)
            or (p["build"] > first and p["previous"] is not None), "Unexpected initial build or missing feed")
    gh.gate(p)


def verify_remote(p, release_id, files, published):
    release = gh.api("releases/" + str(release_id))
    require(release["id"] == release_id and release["author"]["login"] == gh.OWNER
            and release["draft"] is (not published) and release["prerelease"] is True
            and release["tag_name"] == c.tag(p) and release["target_commitish"] == p["source"],
            "Wrong draft owner, tag, type or target")
    assets = {a["name"]: a for a in release["assets"]}
    require(len(assets) == len(release["assets"]) and assets.keys() == files.keys(),
            "Unexpected set of public files")
    for name, expected in files.items():
        item = assets[name]
        require(c.positive(item["id"]) and item["uploader"]["login"] == gh.OWNER and not item.get("label")
                and item["state"] == "uploaded" and item["size"] == len(expected)
                and item["digest"] == "sha256:" + c.sha(expected), "GitHub asset changed")
        actual = gh.gh("api", "-H", "Accept: application/octet-stream",
                       gh.PREFIX + "releases/assets/" + str(item["id"]))
        require(actual == expected, "Uploaded bytes differ")
    return {name: obj["id"] for name, obj in assets.items()}


def publish(p, notes, assets, pointer):
    require(c.read_pointer(pointer, p["public_key"]) == c.parse(c.manifest(p)), "Wrong signed metadata")
    tag = c.tag(p)
    files = {c.POINTER: pointer, PUB: (p["public_key"] + "\n").encode("ascii"), "SHA256SUMS": c.sums(p)}
    for ext in ("zip", "dmg"):
        name = c.name(p, ext)
        data = (assets / name).read_bytes()
        require(len(data) == p[ext]["size"] and c.sha(data) == p[ext]["sha256"], "Archive changed")
        files[name] = data
    title = f"Hex Metal · Blood beta {p['version']}"
    body = ("For Apple Silicon on macOS 26 or later. This independent build is signed by Hex Metal "
            "and is **not notarised by Apple**. macOS may block the first launch.\n\n"
            "### What’s new\n\n" + "\n".join("- " + line for line in notes.splitlines()) +
            "\n\nIf you already have a public Hex Metal build, choose **Check for Updates…** "
            "in the menu bar, then **Restart to Update…** when you’re ready. "
            "For a first install or a private build, verify the DMG or ZIP against "
            f"\u0060SHA256SUMS\u0060 before installation.\n\nBuild {p['build']} · source {p['source']}")
    gh.gate(p)
    latest = gh.api("releases/latest")["id"]
    draft = gh.api("releases", "POST", draft=True, prerelease=True, make_latest="false",
                   tag_name=tag, target_commitish=p["source"], name=title, body=body)
    rid = draft["id"]
    require(c.positive(rid) and draft["draft"] is True and draft["prerelease"] is True
            and draft["tag_name"] == tag and draft["target_commitish"] == p["source"]
            and draft["author"]["login"] == gh.OWNER and not draft["assets"], "Unexpected draft")
    print("Created dedicated Blood draft", rid, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for filename, data in files.items():
            path = Path(tmp) / filename
            path.write_bytes(data)
            paths.append(path)
        gh.gh("release", "upload", tag, *paths, "--repo", c.REPO)
    ids = verify_remote(p, rid, files, False)
    gh.gate(p)
    gh.api("releases/" + str(rid), "PATCH", draft=False, prerelease=True, make_latest="false",
           tag_name=tag, target_commitish=p["source"], name=title, body=body)
    require(verify_remote(p, rid, files, True) == ids, "Published asset IDs changed")
    require(gh.api("releases/latest")["id"] == latest, "Latest changed during publication")
    gh.advance(p, pointer, owner=True)
    print("Verified https://github.com/" + c.REPO + "/releases/tag/" + tag)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--identity-dir", type=Path, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    p, notes = local_input(args.assets, args.source, args.identity_dir)
    bind(p)
    pointer = signed_pointer(p, args.identity_dir)
    print("Verified public packages and signed manifest for", c.tag(p), flush=True)
    if args.publish:
        publish(p, notes, args.assets, pointer)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        raise SystemExit("Blood release stopped. Check the draft, tag and feed before retrying. " + reason) from None
