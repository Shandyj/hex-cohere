"""GitHub transport for one repository, one immutable prerelease and one feed."""
import base64
import os
from pathlib import Path
import re
import subprocess
import tempfile

from channel import (CHANNEL, DEFAULT, FEED, OID, POINTER, REPO, check_newer, compact,
                     digest, manifest, matches, name, parse, positive, read_pointer,
                     require, sha, sums, tag, verify_files)

OWNER = REPO.split("/")[0]
BRANCH = "refs/heads/" + DEFAULT
PREFIX = "repos/" + REPO + "/"


def gh(*args, body=None, output=subprocess.PIPE):
    return subprocess.run(["gh", *args], input=body, stdout=output, stderr=subprocess.PIPE,
                          timeout=240, check=True).stdout


def api(path, method="GET", **data):
    options = ["api", "--method", method, (PREFIX + path).rstrip("/")]
    if method != "GET":
        options.extend(["--input", "-"])
    return parse(gh(*options, body=compact(data) if data else None))


def exact_ref(ref):
    values = api("git/matching-refs/" + ref)
    require(type(values) is list, "Cannot determine ref state")
    values = [v for v in values if v["ref"] == "refs/" + ref]
    if not values:
        return None
    require(len(values) == 1, "Ambiguous release ref")
    obj = values[0]["object"]
    require(obj["type"] == "commit" and matches(obj["sha"], OID), "Expected a direct commit")
    return obj["sha"]


def context():
    env = os.environ
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REF"] == BRANCH
            and env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["GITHUB_RUN_ATTEMPT"] == "1"
            and env["GITHUB_ACTOR"] == env["GITHUB_TRIGGERING_ACTOR"] == OWNER
            and env["GITHUB_WORKFLOW_REF"] == REPO + "/.github/workflows/blood-beta.yml@" + BRANCH
            and matches(env["GITHUB_SHA"], OID), "Only an original owner dispatch on the trusted branch")


def source_tree(commit):
    item = api("git/commits/" + commit)
    require(item["sha"] == commit and matches(item["tree"]["sha"], OID), "Wrong Git commit")
    return item["tree"]["sha"]


def feed_at(commit, public_key):
    tree = api("git/trees/" + source_tree(commit))
    entries = tree["tree"]
    require(tree["truncated"] is False and len(entries) == 1 and entries[0]["path"] == POINTER
            and entries[0]["type"] == "blob" and entries[0]["mode"] == "100644"
            and positive(entries[0]["size"], 2048) and matches(entries[0]["sha"], OID),
            "Feed must contain only the regular signed pointer")
    blob = api("git/blobs/" + entries[0]["sha"])
    require(blob["encoding"] == "base64" and blob["sha"] == entries[0]["sha"], "Wrong feed blob")
    raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
    return read_pointer(raw, public_key)


def history(p, published):
    head = exact_ref("heads/" + FEED)
    require(head == p["previous"], "Feed moved or was deleted. Review a fresh pin")
    old = feed_at(head, p["public_key"]) if head else None
    if old:
        check_newer(p, old)
        require(source_tree(old["source"]) == old["tree"], "Previous source tree mismatch")
        comparison = api(f"compare/{old['source']}...{p['source']}?per_page=1")
        require(comparison["status"] == "ahead" and comparison["behind_by"] == 0
                and positive(comparison["ahead_by"]), "Blood must advance from the last published source")
    # Include *all* Blood tags. A reset/deleted feed, reused sequence or stranded
    # release must stop the next dispatch even if the pointer looks valid.
    refs = api("git/matching-refs/tags/" + CHANNEL + "-")
    require(type(refs) is list, "Cannot read Blood tags")
    found_old = found_new = False
    for ref in refs:
        match = re.fullmatch(r"refs/tags/blood-beta-([1-9][0-9]*)-[0-9a-f]{12}", ref["ref"])
        require(match and ref["object"]["type"] == "commit", "Unexpected Blood tag")
        if published and ref["ref"] == "refs/tags/" + tag(p):
            require(ref["object"]["sha"] == p["source"], "Published tag moved")
            found_new = True
        elif old and ref["ref"] == "refs/tags/" + old["tag"]:
            require(ref["object"]["sha"] == old["source"], "Previous tag moved")
            found_old = True
        else:
            require(old and int(match[1]) < old["build"], "Conflicting or newer published build")
    require(found_old == bool(old) and found_new == published, "Missing or unexpected release tag")


def gate(p, *, published=False):
    repo = api("")
    require(repo["full_name"] == REPO and repo["default_branch"] == DEFAULT
            and repo["visibility"] == "public", "Unexpected repository or default branch")
    require(exact_ref("heads/" + DEFAULT) == os.environ["GITHUB_SHA"], "Stale publisher revision")
    require(exact_ref("heads/blood") == p["source"] and source_tree(p["source"]) == p["tree"],
            "Blood head or tree differs from the tested source")
    rust = api("contents/src/updater/cohere.pub?ref=" + os.environ["GITHUB_SHA"])
    other = base64.b64decode(rust["content"].replace("\n", ""), validate=True).decode("ascii").strip()
    require(matches(other, r"[0-9a-f]{64}") and other != p["public_key"], "Expected a distinct Blood key")
    history(p, published)


def release_assets(p, pointer=None, *, published=False):
    release = api("releases/" + str(p["release_id"]))
    require(release["id"] == p["release_id"] and release["author"]["login"] == OWNER
            and release["draft"] is (not published) and release["prerelease"] is True
            and release["tag_name"] == tag(p) and release["target_commitish"] == p["source"],
            "Wrong draft, target, owner or release type")
    if published:
        require(release.get("immutable") is True, "Refusing a mutable public release")
    expected = {name(p, ext): p[ext] for ext in ("zip", "dmg")}
    if pointer is not None:
        for filename, raw in (("SHA256SUMS", sums(p)), (POINTER, pointer)):
            expected[filename] = dict(size=len(raw), sha256=sha(raw))
    assets = {item["name"]: item for item in release["assets"]}
    require(len(assets) == len(release["assets"]) and assets.keys() == expected.keys(),
            "Unexpected set of release assets")
    for filename, record in expected.items():
        asset = assets[filename]
        require(positive(asset["id"]) and asset["state"] == "uploaded"
                and asset["size"] == record["size"] and asset["digest"] == "sha256:" + record["sha256"]
                and not asset.get("label"), "Release asset metadata mismatch")
        if "id" in record:
            require(asset["id"] == record["id"] and asset["uploader"]["login"] == OWNER,
                    "Package ID or uploader mismatch")
    return assets


def download(p, directory, pointer=None, *, published=False):
    assets = release_assets(p, pointer, published=published)
    for filename, asset in assets.items():
        path = directory / filename
        with path.open("xb") as stream:
            gh("api", "-H", "Accept: application/octet-stream",
               PREFIX + "releases/assets/" + str(asset["id"]), output=stream)
        require(digest(path) == asset["digest"][7:], "Downloaded bytes differ from asset metadata")
    verify_files(p, directory)
    if pointer is not None:
        require((directory / "SHA256SUMS").read_bytes() == sums(p)
                and (directory / POINTER).read_bytes() == pointer, "Uploaded metadata changed")
        read_pointer(pointer, p["public_key"])


def advance(p, pointer, *, owner=False):
    # An explicit parent plus an ordinary fast-forward update prevents concurrent
    # writers replacing each other. Creation is distinct and must fail on conflict.
    root = api("git/trees", "POST", tree=[dict(path=POINTER, mode="100644", type="blob",
                                              content=pointer.decode("ascii"))])
    require(matches(root["sha"], OID), "Missing feed tree")
    parents = [p["previous"]] if p["previous"] else []
    authors = {}
    if owner:
        account = parse(gh("api", "user"))
        require(account["login"] == OWNER and positive(account["id"]), "Expected repository owner")
        author = dict(name=OWNER, email=f"{account['id']}+{OWNER}@users.noreply.github.com")
        authors.update(author=author, committer=author)
    commit = api("git/commits", "POST", message="Blood beta " + tag(p), tree=root["sha"], parents=parents, **authors)
    target = commit["sha"]
    require(matches(target, OID) and [x["sha"] for x in commit["parents"]] == parents
            and feed_at(target, p["public_key"]) == parse(manifest(p)), "Feed readback mismatch")
    gate(p, published=True)
    if parents:
        api("git/refs/heads/" + FEED, "PATCH", sha=target, force=False)
    else:
        api("git/refs", "POST", ref="refs/heads/" + FEED, sha=target)
    require(exact_ref("heads/" + FEED) == target, "Feed changed during publication")


def publish(p, signature):
    require(matches(signature, r"[0-9a-f]{128}"), "Missing signature")
    pointer = signature.encode("ascii") + b"\n" + manifest(p)
    read_pointer(pointer, p["public_key"])
    gate(p)
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        download(p, directory)
        (directory / POINTER).write_bytes(pointer)
        (directory / "SHA256SUMS").write_bytes(sums(p))
        # No --clobber, no candidate-controlled URLs, and no binary re-upload.
        gh("release", "upload", tag(p), directory / POINTER, directory / "SHA256SUMS", "--repo", REPO)
    with tempfile.TemporaryDirectory() as work:
        download(p, Path(work), pointer)
    gate(p)
    release_assets(p, pointer)
    result = api("releases/" + str(p["release_id"]), "PATCH", draft=False,
                 tag_name=tag(p), target_commitish=p["source"], prerelease=True, make_latest="false",
                 name="Hex Metal · Blood beta " + p["version"],
                 body=f"Unofficial Apple Silicon distribution. Developer ID signed and notarised.\n\n"
                      f"Build {p['build']} from {p['source']} (tree {p['tree']}).\n"
                      "Verify SHA256SUMS before installing Hex Metal.app.")
    require(result["id"] == p["release_id"] and result["prerelease"] is True
            and result["draft"] is False, "Publication failed")
    with tempfile.TemporaryDirectory() as work:
        download(p, Path(work), pointer, published=True)
    advance(p, pointer)
