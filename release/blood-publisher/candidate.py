"""Check a local Mac distribution before upload or emit a non-approved review record."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from channel import (CHANNEL, MAX_PACKAGE, digest, identity, name, require, sums,
                     trust, validate)
from preflight import preflight


def revision(source):
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", source, "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=/dev/null", *args], stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL).decode("ascii").strip()

    require(git("rev-parse", "--show-prefix") == ""
            and not git("status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"),
            "Use the root of the clean, reviewed distribution checkout")
    return git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")


def candidate(args):
    policy = trust()
    source, tree = revision(args.source_dir)
    p = dict(channel=CHANNEL, source=source, tree=tree, build=args.build, version=args.version,
             team=policy["team"], public_key=policy["public_key"], approved=False)
    identity(p)
    require(args.assets.is_absolute() and args.assets.is_dir() and not args.assets.is_symlink(),
            "Use an absolute, unlinked distribution directory")
    for ext in ("zip", "dmg"):
        path = args.assets / name(p, ext)
        size = path.stat().st_size
        require(0 < size <= MAX_PACKAGE, "Invalid package size")
        p[ext] = dict(size=size, sha256=digest(path))
    checksums = args.assets / "SHA256SUMS"
    require(not checksums.is_symlink() and checksums.is_file() and checksums.read_bytes() == sums(p),
            "Check both distribution files against SHA256SUMS")
    preflight(p, args.assets)
    require(revision(args.source_dir) == (source, tree), "Source changed during verification")
    if args.command == "inspect":
        print("Mac distribution preflight passed. No release approved.")
        return
    p.update(release_id=args.release_id, previous=None if args.previous == "initial" else args.previous)
    p["zip"]["id"] = args.zip_id
    p["dmg"]["id"] = args.dmg_id
    validate(p, policy, approved=False)
    print(json.dumps(p, sort_keys=True, indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--build", type=int, required=True)
    parser.add_argument("--version", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect")
    pin = commands.add_parser("pin")
    pin.add_argument("--release-id", type=int, required=True)
    pin.add_argument("--zip-id", type=int, required=True)
    pin.add_argument("--dmg-id", type=int, required=True)
    pin.add_argument("--previous", required=True, help="Full feed commit or initial")
    try:
        candidate(parser.parse_args())
    except ValueError as error:
        raise SystemExit(f"Distribution rejected — {error}") from None
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Distribution rejected — missing trusted input or verification tool failure") from None
