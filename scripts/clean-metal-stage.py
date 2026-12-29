#!/usr/bin/env python3
"""Reclaim only reproducible compiler outputs after both packages pass verification."""
import argparse
import json
import os
from pathlib import Path
import re
import stat

from metal_inputs import BUILD, CODE, KERNELS, LICENSE, RECEIPT, outputs, require, sha


def regular(path):
    info = path.lstat()
    require(path.resolve() == path and stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid() and info.st_nlink == 1,
            "Refusing a linked, shared or unowned file")
    return info


def verified_receipt(out):
    require(out.is_absolute() and out.resolve() == out and out.is_dir(), "Invalid release directory")
    for name in ("verification.json", "archive-verification.json", "SHA256SUMS"):
        regular(out / name)
    app = json.loads((out / "verification.json").read_bytes())
    report = json.loads((out / "archive-verification.json").read_bytes())
    version = app["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+-beta\.\d+\.\d+", version)
            and report["bundle"] == app["bundle"] == "com.shandyj.hex-metal.blood"
            and report["version"] == version
            and report["bundle_receipt_sha256"] == sha(out / "verification.json")
            and app["strict_deep"] is True and report["strict_deep"] is True
            and all(report[k] is True for k in ("zip_extracted", "dmg_readonly", "dmg_detached")),
            "Archive verification missing or mismatched")
    checks = {}
    for ext in ("zip", "dmg"):
        name = f"Hex-Metal-{version}-arm64.{ext}"
        regular(out / name)
        checks[name] = sha(out / name)
    require(report["sha256"] == checks and (out / "SHA256SUMS").read_bytes() ==
            "".join(f"{digest}  {name}\n" for name, digest in checks.items()).encode(),
            "Keep staging until both verified installers are intact")
    return app["build"]


def staged_files(build, receipt):
    require(build.resolve() == build and build.is_dir(), "Unsafe build folder")
    kernels = build / "CohereMetalKernels"
    require(set(p.name for p in build.iterdir()) == {*CODE, LICENSE, kernels.name, RECEIPT}
            and not kernels.is_symlink() and kernels.is_dir(),
            "Unexpected or incomplete stage. Leave all files for review")
    files = [build / name for name in (*CODE, LICENSE)] + [kernels / k for k in KERNELS] + [build / RECEIPT]
    for path in files:
        regular(path)
    require(json.loads((build / RECEIPT).read_bytes()) == receipt and outputs(build) == receipt["binaries"],
            "The current stage belongs to another build or has changed")
    return files


def compiler_files():
    # Only the coordinator's disposable object/module caches. Never walk the
    # user's normal cache, the warm Blood store, a toolchain or a profile.
    work = Path(os.environ["WORK"])
    require(work.is_absolute() and work.resolve() == work and work.name == "main"
            and work == Path(os.environ["D"]) / "main" and (work / "phase.py").is_file()
            and (work.parent / "compute.lock").is_file()
            and Path(os.environ["XDG_CACHE_HOME"]) == work / "cache"
            and Path(os.environ["CLANG_MODULE_CACHE_PATH"]) == work / "clang",
            "Compiler cleanup requires the isolated release coordinator")
    for root, pattern in [
        (work / "cache/blood/objs", r"(?:[co][a-f0-9]{64}\.o(?:\.rcpt)?|object_receipt/[a-f0-9]{64}\.k2[rg])"),
        (work / "clang", r"(?:[A-Z0-9]+/[\w.-]+\.pcm|[\w.-]+\.swiftmodule)"),
    ]:
        require(root.resolve() == root, "Refusing redirected caches")
        for path in root.rglob("*"):
            if re.fullmatch(pattern, path.relative_to(root).as_posix()):
                regular(path)
                yield path


def clean(out, apply=False, caches=False):
    receipt = verified_receipt(out)
    files = staged_files(BUILD, receipt)
    if caches:
        files += list(compiler_files())
    plan = [(p, regular(p)) for p in files]
    size = sum(info.st_size for _, info in plan)
    if apply:
        for path, expected in plan:
            require(regular(path) == expected, "File changed during cleanup")
            path.unlink()
        (BUILD / "CohereMetalKernels").rmdir()
        BUILD.rmdir()
    print(f"{'Removed' if apply else 'Would remove'} {len(files)} generated files ({size} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--compiler-caches", action="store_true")
    args = parser.parse_args()
    clean(args.output, args.apply, args.compiler_caches)
