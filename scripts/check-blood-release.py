#!/usr/bin/env python3
"""Read-only upstream discovery. Never execute a command obtained from a feed."""
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "release/blood-base.json"
API = "https://api.github.com/repos/anomalyco/hex"
FEED = "https://anoma.ly/release/hex/desktop/beta.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def get(url):
    out = subprocess.check_output(["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error",
                                   "--proto", "=https", "--max-time", "25", "--max-filesize", "4194304", url])
    return json.loads(out)


def utc(value):
    return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def sha(value, length=40):
    require(re.fullmatch("[0-9a-f]{" + str(length) + "}", value), "Unexpected hash format")
    return value


def select(feed, runs):
    require((feed["schema"], feed["app"], feed["artifact"], feed["channel"]) == (1, "hex", "desktop", "beta"),
            "Unexpected official channel")
    release = feed["release"]
    version = release["version"]
    sequence = feed["sequence"]
    require(type(sequence) is int and sequence > 0 and re.fullmatch(r"\d+\.\d+\.\d+-beta\.\d+", version)
            and version not in release["revoked_versions"] and release["rollout_percent"] == 100,
            "Invalid, revoked or partial release")
    target = release["targets"]["macos-arm64"]
    digest = sha(target["sha256"], 64)
    require(target["url"] == "/release/hex/files/" + digest + "/Hex.zip" and type(target["size"]) is int
            and target["size"] > 0, "Unexpected arm64 asset")
    stamp = utc(feed["published_at"])
    candidates = [r for r in runs if r["event"] == "workflow_dispatch" and r["head_branch"] == "blood"
                  and r["path"] == ".github/workflows/release.yml" and r["conclusion"] == "success"
                  and r["repository"]["full_name"] == "anomalyco/hex"
                  and utc(r["created_at"]) <= stamp and 0 <= (utc(r["updated_at"]) - stamp).total_seconds() <= 180]
    require(len(candidates) == 1, "Release run needs manual reconciliation")
    run = candidates[0]
    require(type(run["id"]) is int, "Invalid release reference")
    return dict(version=version, sequence=sequence, published_at=feed["published_at"],
                source=sha(run["head_sha"]), run_id=run["id"], macos_arm64_sha256=digest, macos_arm64_size=target["size"])


def verified_release():
    feed = get(FEED)
    runs = get(API + "/actions/workflows/release.yml/runs?branch=blood&event=workflow_dispatch&per_page=10")
    result = select(feed, runs["workflow_runs"])
    jobs = get(API + "/actions/runs/" + str(result["run_id"]) + "/jobs?per_page=100")["jobs"]
    for name in ("verify-macos (unprivileged)", "publish (anoma.ly/release)"):
        matches = [j for j in jobs if j["name"] == name and j["conclusion"] == "success"
                   and j["head_sha"] == result["source"]]
        require(len(matches) == 1, "Missing Mac verification or publication job")
        if name.startswith("publish"):
            require(utc(matches[0]["started_at"]) <= utc(result["published_at"]) <= utc(matches[0]["completed_at"]),
                    "Publication timestamp does not match CI")
    return result


def classify(old, new):
    if old == new:
        return "unchanged"
    require(new["sequence"] > old["sequence"], "Replayed or inconsistent release")
    require(new["source"] != old["source"], "Check packaging-only release manually")
    return "review_required"


def main():
    old = json.loads(PIN.read_text())
    head = sha(get(API + "/branches/blood")["commit"]["sha"])
    new = verified_release()
    status = classify(old, new)
    subprocess.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", sha(old["source"]), "HEAD"],
                   cwd=ROOT, check=True)
    print(json.dumps(dict(status=status, published=new, branch_head=head,
                          unreleased_head=head != new["source"]), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as ex:
        print("Upstream reconciliation stopped. No changes made.", type(ex).__name__, file=sys.stderr)
        sys.exit(1)
