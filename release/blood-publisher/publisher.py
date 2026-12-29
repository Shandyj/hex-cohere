"""Trusted workflow entry points. See README.md for the review boundary."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from channel import (approval, compact, manifest, read_pointer, require, sha)
from github import context, download, gate, publish
from preflight import preflight


def emit(key, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as out:
        out.write(f"{key}={value}\n")


def sign(p):
    # The job receives no packages. Only a valid, reviewed Blood manifest can
    # reach openssl. Never write a key to disk, an argument, a log or an output.
    key = os.environ.pop("BLOOD_UPDATE_ED25519")
    require(key.startswith("-----BEGIN PRIVATE KEY-----") and
            key.rstrip().endswith("-----END PRIVATE KEY-----"), "Expected an unencrypted PKCS#8 key")
    body = manifest(p)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "manifest.json"
        path.write_bytes(body)
        proc = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", "/dev/stdin",
                               "-in", path], input=key.encode("ascii"), capture_output=True, timeout=10)
        del key
        require(proc.returncode == 0 and len(proc.stdout) == 64, "Signing failed")
        signature = proc.stdout.hex()
    read_pointer(signature.encode("ascii") + b"\n" + body, p["public_key"])
    emit("signature", signature)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fetch", "verify", "recheck", "sign", "publish"))
    command = parser.parse_args().command
    context()
    p = approval()
    binding = sha(compact(p))
    packages = Path(os.environ["RUNNER_TEMP"]) / "blood-packages"
    if command == "fetch":
        gate(p)
        packages.mkdir(mode=0o700)
        download(p, packages)
        return
    if command == "verify":
        preflight(p, packages)
        emit("verified", binding)
        return
    require(os.environ["VERIFIED"] == binding, "Distribution verification missing or stale")
    if command == "recheck":
        gate(p)
    elif command == "sign":
        sign(p)
    else:
        publish(p, os.environ["SIGNATURE"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        # Never echo downloaded strings, tool output or environment values.
        reason = str(error) if type(error) is ValueError else "Input or tool failure"
        raise SystemExit(f"Blood publisher stopped — {reason}") from None
