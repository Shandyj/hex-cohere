#!/usr/bin/env python3
"""Assemble and verify Hex Metal. Apple Development is the private, offline default."""
import argparse
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import tempfile

from metal_inputs import (ROOT, BUILD, CODE, COMPILER, KERNELS, LICENSE, TINY, VENDOR,
                          checked_build, outputs, release_notes, require, sha, write_json)

from metal_distribution import AUTHORITY, Distribution

from metal_public import BloodRelease, ISSUER, PUBLIC_KEY

DISTRIBUTION = None
BLOOD = None
PRODUCT = ROOT / "scripts/hex-metal"
INFO = PRODUCT / "Info.plist"
PLIST = plistlib.loads(INFO.read_bytes())
ENTITLEMENTS = ROOT / "scripts/entitlements-release.plist"
NAME = "Hex Metal"
BUNDLE_ID = "com.shandyj.hex-metal.blood"
APP = NAME + ".app"
VERSION = PLIST["CFBundleShortVersionString"]
BASE = "Hex-Metal-" + VERSION + "-arm64"
VAD = "silero-vad-v6.2-F32.gguf"
VAD_SHA256 = "0d871a800c420fdd5d1b17a3aea4296d1c39608f0ff4a9295eb76457eb1c88e6"
RES = Path("Contents/Resources")
EXE, SWIFT, DSP, LIBRARY, UPDATER, RUST_VIEW = (Path("Contents") / directory / name
                   for directory, name in zip(("MacOS", "MacOS", "Frameworks", "MacOS", "MacOS", "MacOS"), CODE))
IDENTIFIERS = {SWIFT: BUNDLE_ID + ".cohere-metal", DSP: BUNDLE_ID + ".dsp", EXE: BUNDLE_ID,
               LIBRARY: BUNDLE_ID + ".hex-library", UPDATER: BUNDLE_ID + ".hex-update",
               RUST_VIEW: BUNDLE_ID + ".hex-rust-view"}
SIGNING_HOME = os.environ.get("HEX_METAL_SIGNING_HOME", os.environ["HOME"])


def run(tool, *args, details=False):
    # Keep identity and path information out of logs, errors and receipts.
    signing = tool in ("security", "codesign")
    env = None
    if signing:
        env = dict(HOME=SIGNING_HOME, PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                   TMPDIR=os.environ.get("TMPDIR", "/tmp"), LC_ALL="en_US.UTF-8")
    try:
        result = subprocess.run(["/usr/bin/" + tool, *args], env=env, cwd=ROOT,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                umask=0o022 if tool in ("codesign", "ditto") else 0o077,
                                timeout=120 if signing else None)
    except subprocess.TimeoutExpired:
        raise SystemExit("Local signing tool timed out. Check Keychain availability.") from None
    if result.returncode:
        message = f"{tool} {args[0]} failed ({result.returncode})"
        for reason in ("User interaction is not allowed", "errSecInternalComponent",
                       "User canceled", "resource fork", "CSSMERR_TP_NOT_TRUSTED",
                       "Resource busy", "no mountable file systems", "Operation not permitted",
                       "a sealed resource is missing or invalid", "code object is not signed at all"):
            if reason.encode().lower() in (result.stdout + result.stderr).lower():
                message += " — " + reason
                break
        raise SystemExit(message)
    return result.stdout + result.stderr if details else result.stdout


def authority():
    if BLOOD:
        return ISSUER
    return AUTHORITY if DISTRIBUTION else "Apple Development"


def expected_info():
    variant = DISTRIBUTION or BLOOD
    return plistlib.dumps(variant.plist) if variant else INFO.read_bytes()


def identity():
    if BLOOD:
        return BLOOD.leaf
    listing = run("security", "find-identity", "-v", "-p", "codesigning")
    if DISTRIBUTION:
        matches = re.findall(rb'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"Developer ID Application: [^"]+ '
                             rb'\(' + DISTRIBUTION.team.encode() + rb'\)"\s*$', listing, re.M)
        require(len(matches) == 1, "Expected one Developer ID Application identity for the approved team")
        return matches[0].decode()
    choices = re.findall(rb'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"Apple Development: [^"]+"\s*$', listing, re.M)
    require(len(choices) == 1, "Expected one valid Apple Development identity in the local keychain")
    return choices[0].decode()


def sign(app, leaf):
    if BLOOD:
        return BLOOD.sign(app, IDENTIFIERS, ENTITLEMENTS)
    # Signing the bundle signs its main executable and seals the nested code.
    for relative in (SWIFT, DSP, LIBRARY, UPDATER, RUST_VIEW, Path(".")):
        extra = ("--entitlements", ENTITLEMENTS) if relative == Path(".") else ()
        run("codesign", "--force", "--options", "runtime", "--timestamp" if DISTRIBUTION else "--timestamp=none",
            "--identifier", IDENTIFIERS.get(relative, BUNDLE_ID), *extra, "--sign", leaf, app / relative)


def verify_signature(app, leaf):
    teams = set()
    for relative, identifier in [*IDENTIFIERS.items(), (Path("."), BUNDLE_ID)]:
        path = app / relative
        if BLOOD:
            BLOOD.verify(run, path, identifier)
            continue
        run("codesign", "--verify", "--strict", f'-R=certificate leaf = H"{leaf}"', path)
        info = run("codesign", "-dvv", path, details=True)
        team = re.search(rb"^TeamIdentifier=([A-Z0-9]{10})$", info, re.M)
        if DISTRIBUTION:
            DISTRIBUTION.verify(info)
        require(team and ("Authority=" + authority() + ": ").encode() in info and b"(runtime)" in info
                and b"Signature=adhoc" not in info and f"Identifier={identifier}\n".encode() in info,
                "Wrong identity, identifier or runtime flags on " + path.name)
        teams.add(team.group(1))
    require(BLOOD or len(teams) == 1, "Mismatched development teams")
    run("codesign", "--verify", "--strict", "--deep", app)
    sealed = plistlib.loads(run("codesign", "-d", "--entitlements", "-", "--xml", app))
    require(sealed == plistlib.loads(ENTITLEMENTS.read_bytes()), "Unexpected sealed entitlements")
    notes = release_notes((ROOT / "src/release_notes.blood").read_text(), VERSION, PLIST["CFBundleVersion"])
    require(notes.encode() in (app / EXE).read_bytes(), "Signed app is missing the expected release notes")


def check_code(app):
    for relative in IDENTIFIERS:
        path = app / relative
        require(run("lipo", "-archs", path).strip() == b"arm64", "Expected arm64 " + path.name)
        deps = [line.strip().split(" (compatibility")[0]
                for line in run("otool", "-L", path).decode().splitlines()[1:]]
        if relative in (SWIFT, DSP):
            require(deps and deps.pop(0) == "@rpath/" + path.name, "Unexpected dylib install name")
        loads = run("otool", "-l", path).decode()
        minimum = re.search(r"^\s+minos ([0-9.]+)", loads, re.M)
        if not minimum:
            minimum = re.search(r"cmd LC_VERSION_MIN_MACOSX\s+cmdsize \d+\s+version ([0-9.]+)", loads)
        require(minimum and tuple(map(int, minimum.group(1).split("."))) <= (26, 0, 0),
                "Check macOS deployment target in " + path.name)
        paths = re.findall(r"^\s+path (.*?) \(offset \d+\)", loads, re.M)
        for value in deps + paths:
            require(value.startswith(("/usr/lib/", "/System/Library/"))
                    or value == "@executable_path/../Frameworks", "Unexpected dependency in " + path.name)
    symbols = run("nm", "-gU", app / SWIFT).split()
    embedded = set(run("nm", "-gU", app / EXE).split())
    dsp = {s for s in run("nm", "-gU", app / DSP).split() if s.startswith(b"_hex_dsp_")}
    require(b"_hex_dsp_abi_version" in dsp and dsp <= embedded, "Missing embedded DSP entry points")
    exe = (app / EXE).read_bytes()
    require(b"@executable_path/libHexCohereMetal.dylib" in exe
            and b"live-bench" not in exe and b"_hex_mac_bench" not in exe, "Wrong desktop executable")
    for name in ("load", "supported", "transcribe", "transcribe_cancellable",
                 "keep_warm_async", "free_string", "release"):
        symbol = ("hex_cohere_metal_" + name).encode()
        require(b"_" + symbol in symbols and b"_" + symbol in embedded, "Missing Swift bridge symbol " + name)


def resources(detector):
    if BLOOD:
        yield PUBLIC_KEY, "blood-beta.pub"
    yield detector, VAD
    yield ROOT / "LICENSE", "LICENSE"
    yield TINY / "include/LICENSE", "Licenses/TinyASR-LICENSE"
    yield BUILD / LICENSE, "Licenses/" + LICENSE
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "UNICODE-LICENSE.txt"):
        yield COMPILER / name, "Licenses/Blood-" + name
    yield VENDOR / "share/licenses/transcribe/LICENSE.silero_vad", "Licenses/LICENSE.silero_vad"
    for name in ("hex_hud.metal", "app_icon.metal", "keycap.metal"):
        yield ROOT / "shaders" / name, name
    for name in ("ui_types.metal.inc", "shaders.metal.inc"):
        yield ROOT / "pkg/ui/mac" / name, name
    for name in ("default.metallib", "ggml-tensor.metallib"):
        yield VENDOR / "metallib" / name, name
    for name in KERNELS:
        yield BUILD / "CohereMetalKernels" / name, "CohereMetalKernels/" + name

    # Never recursively copy an asset folder containing untracked user files.
    folders = ("resources/BloodHex.icns", "resources/icons", "resources/sounds")
    run("git", "diff", "--quiet", "--no-ext-diff", "HEAD", "--", *folders)
    for entry in run("git", "ls-tree", "-rz", "--name-only", "HEAD", "--", *folders).split(b"\0"):
        if not entry:
            continue
        name = Path(os.fsdecode(entry)).relative_to("resources")
        if name.name in ("guide.wgsl", "guide.hlsl"):
            continue
        require(name.suffix in (".ttf", ".png", ".icns", ".metal", ".txt", ".wav"),
                "Review new macOS resource type")
        yield ROOT / "resources" / name, name


def notices():
    original = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    statement = "No model weights are bundled inside the application."
    require(original.count(statement) == 1 and original.count("`7e3eca5`") == 1,
            "Review changes to the upstream model and transcribe notices")
    return original.replace(statement, "\n" + (PRODUCT / "NOTICE.md").read_text().strip()).replace(
        "`7e3eca5`", "`7547c1c`")


def manifest(app):
    require(app.is_dir() and not app.is_symlink(), "Missing or linked app")
    files, modes = {}, {}
    for path in sorted(app.rglob("*")):
        require(not path.is_symlink(), "Links are forbidden inside the bundle")
        relative = path.relative_to(app)
        mode = stat.S_IMODE(path.stat().st_mode)
        executable = path.is_dir() or relative in IDENTIFIERS
        require(mode & 0o400 and not mode & 0o7022 and bool(mode & 0o100) == executable,
                "Unexpected permissions on " + path.name)
        if BLOOD:
            require(mode == (0o755 if executable else 0o644),
                    "Updater requires exact Unix permissions on " + str(relative))
        modes[str(relative)] = oct(mode)
        if not path.is_dir():
            files[str(relative)] = sha(path)
    return files, modes


def assemble(out, detector):
    require(detector.is_absolute() and detector.is_file() and not detector.is_symlink()
            and detector.stat().st_size == 1241056 and sha(detector) == VAD_SHA256,
            "Provide the pinned Silero v6.2 F32 file via --silero")
    require(PLIST["CFBundleIdentifier"] == BUNDLE_ID and PLIST["CFBundleExecutable"] == EXE.name
            and PLIST["CFBundleName"] == PLIST["CFBundleDisplayName"] == NAME
            and PLIST["LSMinimumSystemVersion"] == "26.0" and "LSEnvironment" not in PLIST
            and f'HEX_VERSION: str = "{VERSION}"' in (ROOT / "src/main.blood").read_text(),
            "Check the bundle identity and source version")
    require(BUILD.resolve() == BUILD, "Unexpected link in build path")
    receipt = checked_build(BUILD)
    if BLOOD:
        require(receipt["checkout_head"] == BLOOD.local, "Wrong local build source")
    require(outputs(BUILD) == receipt["binaries"], "Staged code changed. Rerun scripts/build-cohere.sh")
    with tempfile.TemporaryDirectory(dir=out) as folder:
        app = Path(folder) / APP
        expected = {}
        for src, relative in [(INFO, Path("Contents/Info.plist")),
                              *((BUILD / rel.name, rel) for rel in IDENTIFIERS),
                              *((src, RES / name) for src, name in resources(detector))]:
            dst = app / relative
            dst.parent.mkdir(parents=True, exist_ok=True)
            digest = sha(src)
            if src == INFO and (DISTRIBUTION or BLOOD):
                dst.write_bytes(expected_info())
                digest = sha(dst)
            else:
                shutil.copyfile(src, dst)
            dst.chmod(0o755 if relative in IDENTIFIERS else 0o644)
            require(sha(dst) == digest, "Changed while copying " + dst.name)
            if relative in IDENTIFIERS:
                require(digest == receipt["binaries"][relative.name], "Staged binary changed")
            else:
                expected[str(relative)] = digest
        require(expected[str(RES / VAD)] == VAD_SHA256, "Detector changed")
        notice = RES / "THIRD_PARTY_NOTICES.md"
        (app / notice).write_text(notices())
        (app / notice).chmod(0o644)
        expected[str(notice)] = sha(app / notice)
        run("plutil", "-lint", app / "Contents/Info.plist")
        check_code(app)
        # Keep the enclosing release directory and archives private. Use normal
        # application modes inside so an administrator-owned install can run.
        app.chmod(0o755)
        for path in app.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
            else:
                data = path.read_bytes()
                require(all(os.fsencode(base) + b"/" not in data for base in (ROOT, Path.home(), SIGNING_HOME)),
                        "Build or home path found in " + path.name)
        leaf = identity()
        sign(app, leaf)
        verify_signature(app, leaf)
        if DISTRIBUTION:
            require(receipt["checkout_head"] == DISTRIBUTION.source, "Unreviewed source")
            submission = Path(folder) / "notary.zip"
            run("ditto", "-c", "-k", *DITTO, "--keepParent", app, submission)
            DISTRIBUTION.notarize(submission, app)
            verify_signature(app, leaf)
        files, modes = manifest(app)
        ticket = {"Contents/CodeResources"} if DISTRIBUTION else set()
        require(all(files.get(name) == value for name, value in expected.items())
                and set(files) == ticket | set(expected) | {str(p) for p in IDENTIFIERS} | {"Contents/_CodeSignature/CodeResources"},
                "Unexpected bundle contents")
        write_json(Path(folder) / "verification.json",
                   dict(bundle=BUNDLE_ID, version=VERSION, sequence=PLIST["CFBundleVersion"], arch="arm64",
                        build=receipt, files=files, modes=modes, signing=authority(), strict_deep=True,
                        hardened_runtime=True, notarised=bool(DISTRIBUTION), private=not (DISTRIBUTION or BLOOD)))
        app.rename(out / APP)
        (Path(folder) / "verification.json").rename(out / "verification.json")
    print(f"Verified {APP} with {len(files)} files and {authority()} signatures.")


ARCHIVES = (BASE + ".zip", BASE + ".dmg")
REPORT = "archive-verification.json"
CHECKSUMS = "SHA256SUMS"
DITTO = ("--norsrc", "--noextattr", "--noqtn", "--noacl")


def check_copy(app, receipt, leaf):
    files, modes = manifest(app)
    require(files == receipt["files"] and modes == receipt["modes"] and files[str(RES / VAD)] == VAD_SHA256
            and (app / "Contents/Info.plist").read_bytes() == expected_info(),
            "Bundle differs from the verified private build")
    verify_signature(app, leaf)


def check_dmg(image, receipt, leaf):
    run("hdiutil", "verify", image)
    # Use a private mountpoint outside any automatically removed staging tree.
    # A detach error must never lead to a recursive delete of a mounted volume.
    mount = Path(tempfile.mkdtemp(prefix=".mount-", dir=image.parent.parent))
    try:
        run("hdiutil", "attach", "-nobrowse", "-noautoopen", "-readonly", "-mountpoint", mount, image)
        require(os.path.ismount(mount) and os.statvfs(mount).f_flag & os.ST_RDONLY, "Expected read-only volume")
        link = mount / "Applications"
        require(link.is_symlink() and os.readlink(link) == "/Applications", "Wrong Applications shortcut")
        hidden = {".Trashes", ".fseventsd", ".Spotlight-V100", ".TemporaryItems"}
        require({p.name for p in mount.iterdir()} - hidden == {"Applications", APP}, "Unexpected DMG contents")
        check_copy(mount / APP, receipt, leaf)
    finally:
        if os.path.ismount(mount):
            run("hdiutil", "detach", mount)
        if mount.exists():
            mount.rmdir()


def archive(out):
    receipt = json.loads((out / "verification.json").read_text())
    require(receipt["signing"] == authority() and receipt["notarised"] == bool(DISTRIBUTION)
            and receipt["private"] == (not (DISTRIBUTION or BLOOD)), "Distribution and local receipts may never mix")
    require(receipt["bundle"] == BUNDLE_ID and receipt["version"] == VERSION
            and receipt["sequence"] == PLIST["CFBundleVersion"], "Build receipt mismatch")
    app = out / APP
    leaf = identity()
    check_copy(app, receipt, leaf)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        stage = Path(folder)
        zipfile, dmg = (stage / name for name in ARCHIVES)
        run("ditto", "-c", "-k", *DITTO, "--keepParent", app, zipfile)
        extracted = stage / "extracted"
        run("ditto", "-x", "-k", *DITTO, zipfile, extracted)
        require(list(extracted.iterdir()) == [extracted / APP], "Unexpected ZIP contents")
        check_copy(extracted / APP, receipt, leaf)

        # Reuse the verified extraction. Only the DMG gets an external link.
        (extracted / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-fs", "HFS+", "-format", "UDZO", "-volname", NAME,
            "-srcfolder", extracted, dmg)
        if DISTRIBUTION:
            run("codesign", "--force", "--timestamp", "--sign", leaf, dmg)
            run("codesign", "--verify", "--strict", dmg)
            DISTRIBUTION.notarize(dmg, dmg)
        if BLOOD:
            BLOOD.sign(dmg)
            BLOOD.verify(run, dmg)
        check_dmg(dmg, receipt, leaf)
        check_copy(app, receipt, leaf)
        hashes = {}
        for path in (zipfile, dmg):
            path.chmod(0o600)
            hashes[path.name] = sha(path)
        write_json(stage / REPORT, dict(sha256=hashes, bundle=BUNDLE_ID, version=VERSION,
                                        files_compared=len(receipt["files"]), private=not (DISTRIBUTION or BLOOD),
                                        signing=authority(), strict_deep=True,
                                        zip_extracted=True, dmg_readonly=True, dmg_detached=True,
                                        bundle_receipt_sha256=sha(out / "verification.json")))
        (stage / CHECKSUMS).write_text("".join(f"{value}  {key}\n" for key, value in hashes.items()))
        for name in (*ARCHIVES, REPORT, CHECKSUMS):
            (stage / name).rename(out / name)
    print("Verified ZIP extraction and read-only DMG, detached the image and wrote SHA256SUMS.")


def main():
    global DISTRIBUTION, BLOOD
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("app", "archive"):
        command = commands.add_parser(name)
        command.add_argument("--blood-release", help="Public snapshot SHA for the dedicated unnotarised channel")
        command.add_argument("--identity-dir", type=Path, help="External Hex Metal signing directory")
        command.add_argument("--submit-to-apple", action="store_true",
                             help="Explicitly submit a separately signed Developer ID distribution to Apple")
        command.add_argument("--notary-profile", help="Name of existing Keychain profile, never a password")
        command.add_argument("--output", required=True, type=Path, help="private output directory")
        if name == "app":
            command.add_argument("--silero", required=True, type=Path, help="absolute path to the local detector")
    args = parser.parse_args()
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "Requires Apple Silicon")
    require(re.fullmatch(r"\d+\.\d+\.\d+-beta\.\d+\.\d+", VERSION), "Review the version format")
    require(args.output.is_absolute() and not args.output.is_symlink(), "Use an absolute, unlinked output path")
    out = args.output.resolve()
    require(out != ROOT and ROOT not in out.parents and Path("/Applications") not in out.parents,
            "Choose a private output directory outside the checkout and Applications")
    require(args.submit_to_apple == bool(args.notary_profile), "Apple submission requires both explicit options")
    require(bool(args.blood_release) == bool(args.identity_dir) and not (args.blood_release and args.submit_to_apple),
            "Choose one signing mode and supply both of its inputs")
    if args.blood_release:
        BLOOD = BloodRelease(PLIST, args.blood_release, args.identity_dir)
    if args.submit_to_apple:
        DISTRIBUTION = Distribution(PLIST, args.notary_profile, SIGNING_HOME)
        identity()
    if args.command == "app":
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(out.is_dir() and out.stat().st_uid == os.getuid() and not out.stat().st_mode & 0o077,
            "Expected an owner-only output directory")
    names = [*ARCHIVES, REPORT, CHECKSUMS]
    if args.command == "app":
        names.extend([APP, "verification.json"])
    require(not any(os.path.lexists(out / name) for name in names), "Refusing to overwrite existing output")
    if args.command == "app":
        assemble(out, args.silero)
    else:
        archive(out)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException) as error:
        reason = error.strerror if isinstance(error, OSError) else "invalid input or verification receipt"
        raise SystemExit(f"Hex Metal packaging failed — {reason}") from None
