"""Inspect distribution data on a Mac. Never launch, sign, install or build it."""
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile

from channel import APP, BUNDLE, CHANNEL, EXE, digest, name, require, verify_files

CODE = {"Contents/MacOS/" + EXE: BUNDLE,
        "Contents/MacOS/hex-library": BUNDLE + ".hex-library",
        "Contents/MacOS/hex-rust-view": BUNDLE + ".hex-rust-view",
        "Contents/MacOS/hex-update": BUNDLE + ".hex-update",
        "Contents/MacOS/libHexCohereMetal.dylib": BUNDLE + ".cohere-metal",
        "Contents/Frameworks/libhex_dsp.dylib": BUNDLE + ".dsp"}
ENTITLEMENTS = {"com.apple.security." + feature: True for feature in (
    "device.audio-input", "automation.apple-events", "personal-information.calendars", "device.camera")}
INFO = "Contents/Info.plist"


def check_info(info, p):
    expected = dict(CFBundleName="Hex Metal", CFBundleDisplayName="Hex Metal", CFBundlePackageType="APPL",
                    CFBundleIdentifier=BUNDLE, CFBundleExecutable=EXE, CFBundleVersion=str(p["build"]),
                    CFBundleShortVersionString=p["version"], HexMetalChannel=CHANNEL,
                    HexMetalUpdateKey=p["public_key"], HexMetalSource=p["source"], HexMetalTree=p["tree"])
    require(all(info.get(k) == v for k, v in expected.items()) and "LSEnvironment" not in info,
            "Not the pinned distribution bundle")


def unpack(archive, dest):
    # A single plain app tree, no AppleDouble overlays, links or special files.
    # Create parents ourselves instead of handing input names to an extractor.
    seen = set()
    total = 0
    with zipfile.ZipFile(archive) as z:
        require(0 < len(z.infolist()) <= 8192 and not z.comment, "Unexpected ZIP layout")
        for entry in z.infolist():
            member = entry.filename
            parts = member.removesuffix("/").split("/")
            mode = entry.external_attr >> 16
            key = unicodedata.normalize("NFD", "/".join(parts)).casefold()
            total += entry.file_size
            require(member == entry.orig_filename and parts[0] == APP and key not in seen
                    and all(s and not s.startswith(".") and ":" not in s and "\\" not in s
                            and s.isprintable() for s in parts)
                    and (len(parts) == 1 or parts[1] == "Contents")
                    and not entry.flag_bits & 1 and entry.create_system == 3
                    and total <= 1024**3 and entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "Unsafe ZIP member")
            seen.add(key)
            path = dest.joinpath(*parts)
            if entry.is_dir():
                require(stat.S_ISDIR(mode) and entry.file_size == 0 and stat.S_IMODE(mode) == 0o755,
                        "Invalid ZIP directory")
                path.mkdir(parents=True, exist_ok=True)
            else:
                executable = "/".join(parts[1:]) in CODE
                require(stat.S_ISREG(mode) and stat.S_IMODE(mode) == (0o755 if executable else 0o644),
                        "Unexpected ZIP file type or permissions")
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                require(path.stat().st_size == entry.file_size, "Truncated ZIP member")
                path.chmod(stat.S_IMODE(mode))
    app = dest / APP
    require(app.is_dir(), "Missing application")
    # Parent directories created implicitly also need their distribution modes.
    for folder in [app, *(f for f in app.rglob("*") if f.is_dir())]:
        folder.chmod(0o755)
    return app


def run(tool, *args, details=False):
    executable = "/usr/sbin/spctl" if tool == "spctl" else "/usr/bin/" + tool
    proc = subprocess.run([executable, *args], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=180)
    require(proc.returncode == 0, f"{tool} rejected the distribution or could not verify it")
    return proc.stdout + proc.stderr if details else proc.stdout


def signed(path, team, identifier=None):
    requirement = ('anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
                   'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                   f'and certificate leaf[subject.OU] = "{team}"')
    if identifier:
        requirement += f' and identifier "{identifier}"'
    run("codesign", "--verify", "--strict", "-R=" + requirement, path)
    info = run("codesign", "-dvvv", path, details=True)
    require(re.search(rb"^Authority=Developer ID Application: ", info, re.M)
            and re.search(rb"^Timestamp=.+$", info, re.M)
            and f"TeamIdentifier={team}\n".encode() in info and b"Signature=adhoc" not in info
            and (not identifier or b"(runtime)" in info), "Wrong distribution signature")


def inventory(app):
    def fail(error):
        raise error

    result = {}
    require(app.is_dir() and not app.is_symlink(), "Invalid app root")
    for folder, dirs, files in os.walk(app, onerror=fail, followlinks=False):
        for entry in dirs + files:
            path = Path(folder) / entry
            rel = path.relative_to(app).as_posix()
            mode = path.lstat().st_mode
            is_dir = stat.S_ISDIR(mode)
            require((is_dir or stat.S_ISREG(mode)) and not entry.startswith(".")
                    and stat.S_IMODE(mode) == (0o755 if is_dir or rel in CODE else 0o644),
                    "Unsafe bundle contents")
            if not is_dir:
                require(rel in CODE or rel in (INFO, "Contents/CodeResources", "Contents/_CodeSignature/CodeResources")
                        or rel.startswith("Contents/Resources/"), "Unexpected bundle file")
            result[rel] = None if is_dir else digest(path)
    required = {*CODE, INFO, "Contents/_CodeSignature/CodeResources"}
    require(all(result.get(path) for path in required), "Incomplete signed bundle inventory")
    return result


def verify_app(app, p):
    files = inventory(app)
    check_info(plistlib.loads((app / INFO).read_bytes()), p)
    for relative, identifier in CODE.items():
        binary = app / relative
        require(run("lipo", "-archs", binary).strip() == b"arm64", "Unexpected architecture")
        signed(binary, p["team"], identifier)
    signed(app, p["team"], BUNDLE)
    run("codesign", "--verify", "--deep", "--strict", app)
    sealed = plistlib.loads(run("codesign", "-d", "--entitlements", "-", "--xml", app))
    require(sealed == ENTITLEMENTS, "Unexpected distribution entitlements")
    run("xcrun", "stapler", "validate", app)
    run("spctl", "--assess", "--type", "execute", app)
    return files


def verify_image(dmg, p, expected):
    run("hdiutil", "verify", dmg)
    signed(dmg, p["team"])
    run("xcrun", "stapler", "validate", dmg)
    run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", dmg)
    compare_image(dmg, expected, lambda app: verify_app(app, p))


def compare_image(dmg, expected, verify):
    # Never recursively clean up a mount, including after a failed detach.
    mount = Path(tempfile.mkdtemp(prefix="blood-dmg-"))
    try:
        run("hdiutil", "attach", "-nobrowse", "-noautoopen", "-readonly", "-mountpoint", mount, dmg)
        require(os.path.ismount(mount) and os.statvfs(mount).f_flag & os.ST_RDONLY,
                "Expected a read-only image")
        link = mount / "Applications"
        hidden = {".Trashes", ".fseventsd", ".Spotlight-V100", ".TemporaryItems"}
        require({f.name for f in mount.iterdir()} - hidden == {APP, "Applications"}
                and link.is_symlink() and os.readlink(link) == "/Applications", "Unexpected image contents")
        require(verify(mount / APP) == expected, "ZIP and DMG app contents differ")
    finally:
        if os.path.ismount(mount):
            run("hdiutil", "detach", mount)
        mount.rmdir()


def preflight(p, directory):
    require(platform.system() == "Darwin", "Distribution preflight requires macOS")
    verify_files(p, directory)
    with tempfile.TemporaryDirectory() as tmp:
        app = unpack(directory / name(p, "zip"), Path(tmp))
        verify_image(directory / name(p, "dmg"), p, verify_app(app, p))
    verify_files(p, directory)
