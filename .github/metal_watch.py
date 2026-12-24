"""Scan public upstream histories without checking out or running upstream code."""
import datetime as dt
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
from zoneinfo import ZoneInfo

SOURCES = {
    "hex": ("anomalyco/hex", "dev"),
    "metal": ("BradleyFarquharson/cohere-metal", "main"),
}
BASELINE = {
    "hex": "b39767204ab35f83eedd8cc7ea58f3f65ef8c56e",
    "metal": "7751b76f18fb2db27aea3417a72740ee1e74e704",
    "stable": "v3.9.1",
    "tag_sha": "26e54a836bad1398b825bccd436b67eb573004b5",
}
HEX = re.compile(
    r"^(?:Cargo\.(?:toml|lock)$|build\.rs$|rust-toolchain|\.cargo/|native/|"
    r"scripts/(?:build-app|setup|check)|app/Info\.plist|"
    r"src/(?:transcription|cohere|parakeet|audio|dictation|recognition|meeting[./]|"
    r"local_api|app_settings|app_paths|main\.rs|control|labs|net[./]|durable|"
    r"apple_speech|rune_ui/(?:picker|speech_model|general|onboarding|labs)|"
    r"desktop/(?:i18n\.rs|i18n/cohere|background_process)|macos_rune/))"
)
METAL = re.compile(r"^(?:Package\.|Sources/|Tests/|tools/|.*\.(?:swift|metal|h|mm|cpp)$)")
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
EVENT = "hex-metal-review-v1"


def cmd(*args, cwd=None):
    env = {k: v for k, v in os.environ.items() if k not in ("WATCH_KEY", "WATCH_URL")}
    if args[0] == "git":
        env.pop("GH_TOKEN", None)
    return subprocess.check_output(args, cwd=cwd, env=env, text=True, errors="replace").strip()


def snapshot():
    heads = {}
    for name, (repo, branch) in SOURCES.items():
        heads[name] = cmd("git", "ls-remote", "--exit-code",
                          f"https://github.com/{repo}.git", f"refs/heads/{branch}").split()[0]
    tag = cmd("gh", "api", "repos/anomalyco/hex/releases/latest", "--jq", ".tag_name")
    if not TAG.fullmatch(tag):
        raise ValueError("Unexpected stable release")
    heads.update(stable=tag, tag_sha=cmd("gh", "api", f"repos/anomalyco/hex/commits/{tag}", "--jq", ".sha"))
    validate(heads)
    return heads


def validate(data):
    if not TAG.fullmatch(data["stable"]) or not all(
        SHA.fullmatch(data[k]) for k in ("hex", "metal", "tag_sha")
    ):
        raise ValueError("Invalid upstream revision")


def changed(repo, name, before, after):
    if before == after:
        return []
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", before, after],
                              cwd=repo, stderr=subprocess.DEVNULL,
                              env={"PATH": os.environ["PATH"], "GIT_NO_LAZY_FETCH": "1"})
    if ancestor.returncode:
        return ["History changed or previous revision unavailable"]
    # Per-commit paths catch even changes reverted within the same interval.
    paths = cmd("git", "log", "--first-parent", "--diff-merges=first-parent",
                "--no-renames", "--format=", "--name-only", "-z",
                f"{before}..{after}", cwd=repo).split("\0")
    rule = HEX if name == "hex" else METAL
    return sorted({p for p in paths if rule.match(p)})


def scan(before, after):
    reasons = []
    if (before["stable"], before["tag_sha"]) != (after["stable"], after["tag_sha"]):
        reasons.append("stable")
    for name, (repo, branch) in SOURCES.items():
        if before[name] == after[name]:
            continue
        with tempfile.TemporaryDirectory() as d:
            cmd("git", "clone", "--bare", "--filter=blob:none", "--quiet",
                "--single-branch", "--branch", branch, f"https://github.com/{repo}.git", d)
            paths = changed(d, name, before[name], after[name])
            print(f"{name}: {len(paths)} relevant paths or history changes")
            if paths:
                reasons.append(name)
    return reasons


def payload(before, after, reasons):
    data = dict(kind=EVENT, before=before, after=after, reasons=reasons)
    data["event"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return json.dumps(data, sort_keys=True).encode()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def deliver(body):
    signature = hmac.new(os.environ["WATCH_KEY"].encode(), body, hashlib.sha256).hexdigest()
    url = os.environ["WATCH_URL"]
    if not url.startswith("https://") or not os.environ["WATCH_KEY"]:
        raise SystemExit("Missing monitor secrets")
    request = urllib.request.Request(url, data=body, headers={
        "User-Agent": "Hex-Metal-Review/1", "Content-Type": "application/json",
        "X-Hex-Signature": "sha256=" + signature,
    })
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
            if not 200 <= response.status < 300:
                raise SystemExit("T3 did not accept this event")
            print(f"T3 accepted notification (HTTP {response.status})")
    except Exception as error:
        # Never log the bearer URL or the remote response body.
        raise SystemExit(f"T3 delivery failed ({getattr(error, 'code', 'network')})") from None


def due(previous, today):
    return not previous or (today - dt.date.fromisoformat(previous)).days >= 2


def summary(message):
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as output:
            print(message, file=output)


def main():
    state = Path("metal-watch-state.json")
    previous = json.loads(state.read_text()) if state.exists() else {}
    today = dt.datetime.now(ZoneInfo("Europe/London")).date()
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and not due(previous.get("date"), today):
        summary(f"Between scans. Last scan on {previous['date']}. No agent requested.")
        return
    before = previous.get("heads", BASELINE)
    validate(before)
    after = snapshot()
    print("Upstream revisions", after)
    reasons = scan(before, after)
    if not reasons and os.environ.get("TEST_DELIVERY") == "true":
        reasons = ["connection-check-" + os.environ["GITHUB_RUN_ID"]]
    if reasons:
        print("Requesting review of", ", ".join(reasons))
        deliver(payload(before, after, reasons))
        summary("T3 accepted the request for " + ", ".join(reasons) + ". Review runs on the Mac when online.")
    else:
        summary("No relevant changes. No agent requested.")
    summary(f"\nHex dev `{after['hex'][:12]}` · Stable `{after['stable']}` · Swift `{after['metal'][:12]}`")
    summary(f"\nNext scan due on {today + dt.timedelta(days=2)} at 09:17 UK time.")
    state.write_text(json.dumps({"date": today.isoformat(), "heads": after}))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("scanned=true", file=output)


if __name__ == "__main__":
    main()
