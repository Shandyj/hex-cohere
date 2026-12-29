"""Closed Blood beta wire format and approval policy. No network or key access."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
REPO = "Shandyj/hex-cohere"
DEFAULT = "cohere-dev"
CHANNEL = "blood-beta"
FEED = CHANNEL + "-feed"
POINTER = "Hex-Metal-arm64.update"
BUNDLE = "com.shandyj.hex-metal.blood"
FORMAT = BUNDLE + ".arm64.v1"
APP = "Hex Metal.app"
EXE = "blood-hex"
MAX_PACKAGE = 512 * 1024 * 1024
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}-beta\.{NUMBER}\.{NUMBER}"
OID = r"[0-9a-f]{40}"
HEX = r"[0-9a-f]{64}"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def matches(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def positive(value, limit=2**53 - 1):
    return type(value) is int and 0 < value <= limit


def fields(obj, names):
    require(type(obj) is dict and set(obj) == set(names.split()), "Unexpected record fields")


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Repeated field")
    return result


def parse(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def compact(obj):
    return (json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    require(not path.is_symlink() and path.is_file(), "Expected a regular file")
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def trust():
    policy = parse((ROOT / "trust.json").read_bytes())
    fields(policy, "team public_key first_build")
    require(matches(policy["team"], r"[A-Z0-9]{10}") and
            matches(policy["public_key"], HEX) and policy["public_key"] != "0" * 64 and
            positive(policy["first_build"], 2**31 - 1), "Missing distribution trust anchors")
    return policy


def identity(p):
    require(p["channel"] == CHANNEL and positive(p["build"], 2**31 - 1)
            and matches(p["version"], VERSION), "Invalid channel or version")
    for name in ("source", "tree"):
        require(matches(p[name], OID) and p[name] != "0" * 40, "Invalid source revision")


def validate(p, policy, *, approved=True):
    fields(p, "approved channel source tree version build team public_key previous release_id zip dmg")
    identity(p)
    require(p["approved"] is approved, "Owner review required")
    require(p["team"] == policy["team"] and p["public_key"] == policy["public_key"],
            "Untrusted team or public key")
    first = policy["first_build"]
    require(p["build"] >= first and (
        (p["build"] == first and p["previous"] is None)
        or (p["build"] > first and matches(p["previous"], OID) and p["previous"] != "0" * 40)
    ), "Pin the previous feed commit. Only the reserved first build may initialise the feed")
    require(positive(p["release_id"]), "Invalid draft ID")
    for ext in ("zip", "dmg"):
        asset = p[ext]
        fields(asset, "id size sha256")
        require(positive(asset["id"]) and positive(asset["size"], MAX_PACKAGE)
                and matches(asset["sha256"], HEX), "Invalid asset record")
    require(p["zip"]["id"] != p["dmg"]["id"]
            and p["zip"]["sha256"] != p["dmg"]["sha256"], "Reused package")
    return p


def approval():
    return validate(parse((ROOT / "approval.json").read_bytes()), trust())


def tag(p):
    return f"{CHANNEL}-{p['build']}-{p['source'][:12]}"


def name(p, ext):
    return f"Hex-Metal-{p['version']}-arm64.{ext}"


def sums(p):
    return "".join(f"{p[ext]['sha256']}  {name(p, ext)}\n" for ext in ("zip", "dmg")).encode("ascii")


def verify_files(p, directory):
    for ext in ("zip", "dmg"):
        path = directory / name(p, ext)
        require(not path.is_symlink() and path.is_file() and path.stat().st_size == p[ext]["size"]
                and digest(path) == p[ext]["sha256"], "Asset size or SHA-256 mismatch")


def manifest(p):
    return compact(dict(format=FORMAT, channel=CHANNEL, build=p["build"], tag=tag(p),
                        version=p["version"], source=p["source"], tree=p["tree"],
                        size=p["zip"]["size"], sha256=p["zip"]["sha256"],
                        dmg_sha256=p["dmg"]["sha256"]))


def verify_signature(public_key, body, signature):
    require(matches(public_key, HEX) and len(signature) == 64, "Invalid Ed25519 input")
    with tempfile.TemporaryDirectory() as tmp:
        key, msg, sig = (Path(tmp) / x for x in ("public.der", "manifest", "signature"))
        key.write_bytes(bytes.fromhex("302a300506032b6570032100" + public_key))
        msg.write_bytes(body)
        sig.write_bytes(signature)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER",
                        "-inkey", key, "-in", msg, "-sigfile", sig], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, check=True, timeout=10)


def read_pointer(data, public_key):
    require(130 < len(data) <= 2048, "Unexpected feed size")
    line, sep, body = data.partition(b"\n")
    require(sep and re.fullmatch(rb"[0-9a-f]{128}", line) and body.endswith(b"\n"),
            "Invalid signature framing")
    verify_signature(public_key, body, bytes.fromhex(line.decode("ascii")))
    obj = parse(body)
    fields(obj, "format channel build tag version source tree size sha256 dmg_sha256")
    identity(obj)
    require(obj["format"] == FORMAT and obj["tag"] == tag(obj)
            and positive(obj["size"], MAX_PACKAGE) and matches(obj["sha256"], HEX)
            and matches(obj["dmg_sha256"], HEX) and compact(obj) == body,
            "Invalid signed Blood manifest")
    return obj


def check_newer(p, old):
    def version(obj):
        return tuple(map(int, obj["version"].replace("-beta.", ".").split(".")))
    require(p["build"] > old["build"] and version(p) > version(old),
            "Both build and version must advance")
    require(p["source"] != old["source"] and p["tree"] != old["tree"]
            and p["zip"]["sha256"] != old["sha256"] and p["dmg"]["sha256"] != old["dmg_sha256"],
            "Replayed source or package")
