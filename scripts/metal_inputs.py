"""Pinned inputs and offline build receipts shared by the Hex Metal scripts."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build/cohere"
BRIDGE = ROOT / "libs/hex/host/mac/cohere_metal"
VENDOR = ROOT / "libs/hex/host/vendor/transcribe"
TINY = VENDOR.parent / "tinyasr"
TINY_REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
TINY_FILES = {
    "LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "silero_vad.onnx": "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    "tinyasr.h": "56637eb7785bbe79e38f97dc445ff47773f4f24ae1aa18bf379d1aec177962d5",
}
COMPILER = ROOT / ".toolchain/live-c3b7430d1/bin"
ENGINE = "7751b76f18fb2db27aea3417a72740ee1e74e704"
BLOOD_ARCHIVE = "67037f4b13d6e8eacfd9f320dac2a02f9f6fe393263bed06d02ba281db2d9ee1"
BLOOD_BINARY = "b08e3888f5d24aa9f7974c3585361fc6866b51a3793bbb1fc89dbab342969eef"
PKG = "1004814e753203bdeeb361ab4690c6cddc5efb3bf5113372dfdafad3b815afd7"
IMAGE = "0d83675981d46edb7e17a044a049739e587a789d70c78e747b2deac888c7854c"
TRANSCRIBE = "fe8ca3da27a4ae2bf35d510fd5e190a46e21615a793d646954af4db0d497be82"
SDK = {
    "lib/libtranscribe.a": "d69db577b460a0f6c1bd15c99e6b8372bc4213d9f315c62a975c59548470a3c6",
    "lib/libggml.a": "54ec951c0b1609b7e536c5cf1fc5ae0062f3c9e748372efb9d5930da1f252669",
    "lib/libggml-base.a": "8c3d7c85e08aeb2014936baab6e07df0cb0dc23f2898f0716cb3b21198bc7453",
    "lib/libggml-cpu.a": "af6934e207b8068a4f776c096112a9cd461218c331c5de7dba6b19b0877456e2",
    "lib/libggml-metal.a": "99a032d02cdbbaebfba3d678186752ada2efde637c84410b62164c3b305dfd55",
    "metallib/default.metallib": "24485e53234dee482f729ac06f5e2f2e0900079d2532ebc2e74daf088d67af06",
    "metallib/ggml-tensor.metallib": "b2ae13debc592a697626dc99ace076dacd9ef976e471a585a675222280403da7",
    "share/licenses/transcribe/LICENSE.silero_vad": "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b",
}
KERNELS = {
    "Alignment.metal": "5a5494d14bda0fe74f69e6cda636ff82cfb2f9d150634e8eb697ca95b11c1b9f",
    "Compact.metal": "cf4a28dafca31005332ed8d378c2860eee709cde7fec168d87810ff64cac91b5",
    "Draft.metal": "1f97b911fa1b4fc62f7683dc8a54a410b290210535fa8752fcc751c148682288",
    "Kernels.metal": "f62bb58af86da3722b8f2c2c63e5e0a1407959aa7bec54099176716a0763dfd8",
}
CODE = ("blood-hex", "libHexCohereMetal.dylib", "libhex_dsp.dylib", "hex-library", "hex-update", "hex-rust-view")
LICENSE = "CohereMetal-LICENSE"
RECEIPT = "build.json"


def require(condition, message):
    if not condition:
        raise SystemExit("Hex Metal: " + message)


def sha(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size, "Missing or unsafe " + path.name)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")


def tree_sha(base, names, suffixes=None):
    # Same sorted SHA-256 manifest as install-toolchain.sh. Exclude only the
    # two stamps added by the installer after it checked the image tree.
    files = []
    for name in names:
        root = base / name
        require(root.exists() and not root.is_symlink(), "Missing or linked " + name)
        for path in (root.rglob("*") if root.is_dir() else [root]):
            require(not path.is_symlink(), "Unexpected source link in " + name)
            rel = path.relative_to(base).as_posix()
            if path.is_dir() or rel in ("image/.sha256", "image/.pkg-revision"):
                continue
            if suffixes is None or path.suffix in suffixes:
                files.append(rel)
    digest = hashlib.sha256()
    for name in sorted(files):
        path = base / name
        # Empty files are valid in a source tree.
        value = sha(path) if path.stat().st_size else hashlib.sha256(b"").hexdigest()
        digest.update(f"{value}  {name}\n".encode())
    return digest.hexdigest()


def release_notes(source, version, build):
    """Keep the signed desktop's What's New copy tied to its bundle metadata."""
    require(re.fullmatch(r"[1-9]\d{0,9}", build) and int(build) <= 2**31 - 1
            and f'priv const RELEASE_NOTES_VERSION: str = "{version}"' in source.splitlines()
            and f"priv const RELEASE_NOTES_BUILD: u64 = {build}" in source.splitlines(),
            "Refresh the release note version and build for this package")
    match = re.search(r'^priv const RELEASE_NOTES_BODY: str = "([^"\n]*)"$', source, re.M)
    require(match, "Missing release notes")
    lines = match[1].split(r"\n")
    require(1 <= len(lines) <= 4 and all(line.isprintable() and line == line.strip()
            and 1 <= len(line) <= 140 and "\\" not in line and "$" not in line for line in lines),
            "Supply 1–4 plain release note paragraphs of up to 140 characters each")
    return "\n".join(lines)


def inputs():
    info = plistlib.loads((ROOT / "scripts/hex-metal/Info.plist").read_bytes())
    release_notes((ROOT / "src/release_notes.blood").read_text(),
                  info["CFBundleShortVersionString"], info["CFBundleVersion"])
    require((COMPILER.parent / ".sha256").read_text().strip() == BLOOD_ARCHIVE, "Wrong Blood archive")
    require(sha(COMPILER / "blood") == BLOOD_BINARY, "Wrong Blood compiler")
    require((VENDOR / ".sha256").read_text().strip() == TRANSCRIBE, "Wrong macOS arm64 transcribe SDK")
    for name, digest in SDK.items():
        require(sha(VENDOR / name) == digest, "Wrong transcribe SDK file " + name)
    require((TINY / ".stamp").read_text().strip() == TINY_REV + " aarch64-apple-darwin",
            "Run build-tinyasr.sh with the reviewed macOS arm64 revision")
    for name, digest in TINY_FILES.items():
        require(sha(TINY / "include" / name) == digest, "Wrong TinyASR input " + name)
    packages = ("abi", "objc", "ui", "bsqlite", "verify", "color", "gpu", "motion")
    require(tree_sha(ROOT / "pkg", packages) == PKG, "Restore the pinned Blood packages")
    require(tree_sha(ROOT / "pkg", ("image",)) == IMAGE, "Restore the pinned Blood image package")
    source = tree_sha(ROOT, ("workspace.blood", "src", "cmd", "libs", "vendor", "scripts/build-cohere.sh",
                             "scripts/metal_inputs.py", "tools/hex_library", "tools/hex_update", "tools/hex_rust_view",
                             "scripts/package-cohere.py", "scripts/metal_distribution.py", "scripts/metal_public.py",
                             "release/blood-publisher/blood-identity.json", "release/blood-publisher/blood-beta.pub",
                             "scripts/hex-metal"),
                      {".blood", ".m", ".mm", ".c", ".h", ".inc", ".swift", ".py", ".sh", ".plist", ".md", ".pub", ".json"})
    return {
        "tinyasr": TINY_REV, "tinyasr_sha256": sha(TINY / "lib/libtinyasr.a"),
        "source_sha256": source,
        "checkout_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
        "blood": "0.0.28", "blood_sha256": BLOOD_BINARY, "blood_archive_sha256": BLOOD_ARCHIVE,
        "pkg_commit": "c3b7430d145ebedb7248e0b92a86780d14c8c211", "pkg_sha256": PKG, "image_sha256": IMAGE,
        "transcribe": "7547c1c", "transcribe_archive_sha256": TRANSCRIBE, "cohere_metal": ENGINE,
    }


def prepare(stage, blood):
    require(blood.is_file() and blood.samefile(COMPILER / "blood"), "Run install-toolchain.sh and bootstrap.sh")
    receipt = inputs()
    version = subprocess.check_output([blood, "--version"])
    require(re.search(rb"\b0\.0\.28\b", version), "Expected Blood 0.0.28")
    receipt["swift"] = subprocess.check_output(["xcrun", "swiftc", "--version"]).decode().splitlines()[0]
    receipt["sdk"] = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-version"]).decode().strip()
    repo = os.environ.get("COHERE_METAL_REPO", ROOT / ".toolchain/cohere-metal")

    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", "-C", repo, *args])

    # Read blob bytes from the exact commit, never files from its working tree.
    tree = ENGINE + ":Sources/CohereMetal"
    engine = stage / "engine"
    kernels = stage / "CohereMetalKernels"
    bridge = stage / "bridge"
    for directory in (engine, kernels, bridge):
        directory.mkdir()
    for row in git("ls-tree", tree).decode().splitlines():
        mode, kind, oid, name = row.split()
        require(mode == "100644" and kind == "blob"
                and (name in KERNELS or re.fullmatch(r"[\w+]+\.swift", name)),
                "Review the pinned engine file list")
        folder = kernels if name in KERNELS else engine
        (folder / name).write_bytes(git("cat-file", "blob", oid))
    (stage / LICENSE).write_bytes(git("cat-file", "blob", ENGINE + ":LICENSE"))
    for name in ("Draft.swift", "bridge.swift", "bundle_module.swift", "weight_mapping.swift"):
        shutil.copyfile(BRIDGE / name, bridge / name)
    subprocess.run([sys.executable, "-B", BRIDGE / "stage_engine.py", engine / "Engine.swift"], check=True)
    receipt["swift_sources_sha256"] = tree_sha(stage, ("engine", "bridge"))
    write_json(stage / RECEIPT, receipt)


def outputs(folder):
    kernels = folder / "CohereMetalKernels"
    require(not kernels.is_symlink() and {p.name: sha(p) for p in kernels.iterdir()} == KERNELS,
            "Missing, mismatched or extra Metal kernel")
    require(sha(folder / LICENSE) == "d27edd79177b1a5886e4c99e7ff87225fd38931bc0a1336f79c0e47d6026dd26",
            "Wrong cohere-metal licence")
    return {name: sha(folder / name) for name in CODE}


def checked_build(folder):
    receipt = json.loads((folder / RECEIPT).read_text())
    for key, value in inputs().items():
        require(receipt.get(key) == value, f"Stale {key}. Rerun scripts/build-cohere.sh")
    return receipt


def finish(stage):
    receipt = checked_build(stage)
    require(receipt["swift_sources_sha256"] == tree_sha(stage, ("engine", "bridge")),
            "Swift sources changed during compilation")
    receipt["binaries"] = outputs(stage)
    write_json(stage / RECEIPT, receipt)
    kernels = BUILD / "CohereMetalKernels"
    if kernels.exists() or kernels.is_symlink():
        kernels.rename(stage / "previous-kernels")
    for name in (*CODE, LICENSE, kernels.name, RECEIPT):
        (stage / name).replace(BUILD / name)


if __name__ == "__main__":
    phase, folder, selected = sys.argv[1:]
    try:
        if phase == "prepare":
            prepare(Path(folder), Path(selected))
        elif phase == "finish":
            finish(Path(folder))
        else:
            raise SystemExit("Use scripts/build-cohere.sh")
    except (OSError, subprocess.CalledProcessError) as error:
        item = getattr(error, "filename", None)
        reason = Path(item).name if item else "tool invocation"
        raise SystemExit(f"Hex Metal {phase} failed at {reason}") from None
