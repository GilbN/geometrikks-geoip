"""GitHub writes use the job token. Public downloads use no credentials."""

import base64
import json
import os
import subprocess
from pathlib import Path

from archive import MANIFEST, MANIFEST_LIMIT, Failure, digest, require
from download import download

REPO = "GilbN/geometrikks-geoip"
FEED = "ip2location/" + MANIFEST
PREFIX = "ip2location-"
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def gh(*args, payload=None):
    try:
        return subprocess.run(
            ["gh", *args],
            input=payload,
            capture_output=True,
            check=True,
            timeout=180,
        ).stdout
    except subprocess.SubprocessError:
        raise Failure(f"GitHub {args[0]} operation failed") from None


def api(endpoint, method="GET", *, paginate=False, **fields):
    args = ["api", f"repos/{REPO}/{endpoint}", "--method", method]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    if fields:
        args.extend(["--input", "-"])
    try:
        result = gh(*args, payload=json.dumps(fields).encode() if fields else None)
    except Failure:
        raise Failure(f"GitHub {method} failed for {endpoint}") from None
    pages = json.loads(result) if result else None
    if paginate:
        return [record for page in pages for record in page]
    return pages


def inventory():
    releases = {}
    reserved = set()
    for release in api("releases?per_page=100", paginate=True):
        tag = release["tag_name"]
        if not tag.startswith(PREFIX):
            continue
        reserved.add(tag)
        if not release["draft"]:
            releases[tag] = release
    for ref in api("git/matching-refs/tags/" + PREFIX):
        tag = ref["ref"].removeprefix("refs/tags/")
        if not tag.startswith(PREFIX):
            continue
        require(tag in releases, "IP2Location tag without a published release")
    return releases, reserved


def read_feed():
    tip = api("git/ref/heads/feeds")["object"]["sha"]
    tree = api(f"git/trees/{tip}?recursive=1")
    require(not tree["truncated"], "incomplete feeds tree")
    for entry in tree["tree"]:
        if entry["path"] == FEED:
            require(entry["mode"] == "100644" and entry["size"] <= MANIFEST_LIMIT, "invalid feed file")
            blob = api("git/blobs/" + entry["sha"])
            return base64.b64decode(blob["content"]), entry["sha"]
    return None, None


def update_feed(previous: bytes | None, manifest: bytes, tag: str):
    # The Contents API checks the old blob SHA and preserves other providers' files.
    for attempt in range(3):
        current, sha = read_feed()
        if current == manifest:
            return
        require(current == previous, "feed changed during publication")
        try:
            api(
                "contents/" + FEED,
                "PUT",
                message=f"data(ip2location): publish {tag}",
                branch="feeds",
                content=base64.b64encode(manifest).decode(),
                **({"sha": sha} if sha else {}),
            )
            return
        except Failure:
            if attempt == 2:
                raise


def public_asset(tag: str, name: str, path: Path, limit: int):
    download(f"https://github.com/{REPO}/releases/download/{tag}/{name}", path, limit, ASSET_HOSTS)


def check_assets(release, paths):
    require(len(release["assets"]) == len(paths), "incomplete draft")
    expected = {path.name: (path.stat().st_size, "sha256:" + digest(path)) for path in paths}
    actual = {asset["name"]: (asset["size"], asset["digest"]) for asset in release["assets"]}
    require(actual == expected, "uploaded assets do not match local files")


def publish(tag, paths, notes):
    draft = api(
        "releases",
        "POST",
        tag_name=tag,
        target_commitish=os.environ["GITHUB_SHA"],
        name=tag,
        body=notes,
        draft=True,
    )
    endpoint = f"releases/{draft['id']}"
    try:
        gh("release", "upload", tag, "--repo", REPO, *map(str, paths))
        uploaded = api(endpoint)
        require(uploaded["draft"] and uploaded["tag_name"] == tag, "draft changed during upload")
        check_assets(uploaded, paths)
    except Exception:
        if api(endpoint)["draft"]:
            api(endpoint, "DELETE")
        raise
    # A timeout here can mean GitHub already published. Never delete that release.
    return api(endpoint, "PATCH", draft=False, make_latest="false")
