"""GitHub writes use the job token. Public downloads use no credentials."""

import base64
import json
import os
import subprocess
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from .files import MANIFEST, MANIFEST_LIMIT, Failure, digest, download, require

REPO = "GilbN/geometrikks-geoip"
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class Asset(TypedDict):
    """GitHub's filename, byte count and digest for an uploaded file."""

    name: str
    size: int
    digest: str


class Release(TypedDict):
    """The GitHub release fields used to verify a draft or published tag."""

    id: int
    tag_name: str
    draft: bool
    immutable: NotRequired[bool]
    assets: list[Asset]


class TreeEntry(TypedDict):
    """The Git tree fields used to locate and check a feed file."""

    path: str
    mode: str
    size: int
    sha: str


class Tree(TypedDict):
    """The feed branch entries and GitHub's indicator for an incomplete listing."""

    truncated: bool
    tree: list[TreeEntry]


def is_manual_run() -> bool:
    """Return whether a workflow dispatch started this run."""
    return os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"


def gh(*args: str, payload: bytes | None = None) -> bytes:
    """Run the GitHub CLI without exposing command arguments or error output on failure."""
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


def api(
    endpoint: str, method: str = "GET", fields: dict[str, str | bool] | None = None, *, paginate: bool = False
) -> object:
    """Call the repository API and return decoded JSON. Combine paginated lists into one list."""
    args = ["api", f"repos/{REPO}/{endpoint}", "--method", method]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    if fields:
        args.extend(["--input", "-"])
    try:
        result = gh(*args, payload=json.dumps(fields).encode() if fields else None)
    except Failure:
        raise Failure(f"GitHub {method} failed for {endpoint}") from None
    if not result:
        return None
    pages = json.loads(result)
    if paginate:
        return [record for page in pages for record in page]
    return pages


def release_by_tag(tag: str) -> Release:
    """Fetch a release by its validated tag. Fail if GitHub returns a different tag."""
    release = cast(Release, api(f"releases/tags/{tag}"))
    require(release["tag_name"] == tag, "unexpected release tag")
    return release


def inventory(provider: str) -> tuple[dict[str, Release], set[str]]:
    """Return published releases and all reserved tags, including drafts, for one provider."""
    prefix = provider + "-"
    releases: dict[str, Release] = {}
    reserved: set[str] = set()
    for release in cast(list[Release], api("releases?per_page=100", paginate=True)):
        tag = release.get("tag_name") or ""
        if tag.rpartition("-")[0] != provider:
            continue
        reserved.add(tag)
        if not release["draft"]:
            releases[tag] = release
    for ref in cast(list[dict[str, str]], api("git/matching-refs/tags/" + prefix)):
        tag = ref["ref"].removeprefix("refs/tags/")
        if tag.rpartition("-")[0] != provider:
            continue
        require(tag in releases, "tag without a published release")
    return releases, reserved


def read_feed(provider: str) -> tuple[bytes | None, str | None]:
    """Return the manifest bytes and blob SHA, or two None values if the file is absent."""
    tip = cast(dict[str, dict[str, str]], api("git/ref/heads/feeds"))["object"]["sha"]
    tree = cast(Tree, api(f"git/trees/{tip}?recursive=1"))
    require(not tree["truncated"], "incomplete feeds tree")
    for entry in tree["tree"]:
        if entry["path"] == f"{provider}/{MANIFEST}":
            require(entry["mode"] == "100644" and entry["size"] <= MANIFEST_LIMIT, "invalid feed file")
            blob = cast(dict[str, str], api("git/blobs/" + entry["sha"]))
            return base64.b64decode(blob["content"]), entry["sha"]
    return None, None


def update_feed(provider: str, previous: bytes | None, manifest: bytes, tag: str) -> None:
    """Replace the provider's manifest only if its previous contents still match.

    Retry a failed write against the latest branch tip. If another run already wrote
    the same manifest, leave it in place.
    """
    for attempt in range(3):
        current, sha = read_feed(provider)
        if current == manifest:
            return
        require(current == previous, "feed changed during publication")
        update: dict[str, str | bool] = {
            "message": f"data({provider}): publish {tag}",
            "branch": "feeds",
            "content": base64.b64encode(manifest).decode(),
        }
        if sha:
            update["sha"] = sha
        try:
            # The Contents API checks the old blob SHA and preserves other providers' files.
            api(f"contents/{provider}/{MANIFEST}", "PUT", update)
            return
        except Failure:
            if attempt == 2:
                raise


def asset_url(tag: str, name: str) -> str:
    """Return the permanent release URL before GitHub redirects to temporary storage."""
    return f"https://github.com/{REPO}/releases/download/{tag}/{name}"


def public_asset(tag: str, name: str, path: Path, limit: int) -> None:
    """Download a tagged asset without credentials to check public access."""
    download(asset_url(tag, name), path, limit, ASSET_HOSTS)


def check_assets(release: Release, paths: list[Path]) -> None:
    """Compare every uploaded filename, size and SHA-256 digest with the local files."""
    require(len(release["assets"]) == len(paths), "incomplete draft")
    expected = {path.name: (path.stat().st_size, "sha256:" + digest(path)) for path in paths}
    actual = {asset["name"]: (asset["size"], asset["digest"]) for asset in release["assets"]}
    require(actual == expected, "uploaded assets do not match local files")


def publish(tag: str, paths: list[Path], notes: str, target: str) -> Release:
    """Upload and verify the draft assets before publishing the release at the target commit.

    If an upload or check fails, delete the draft only if GitHub still reports it as a draft.
    """
    draft = cast(
        Release,
        api(
            "releases",
            "POST",
            {"tag_name": tag, "target_commitish": target, "name": tag, "body": notes, "draft": True},
        ),
    )
    endpoint = f"releases/{draft['id']}"
    try:
        gh("release", "upload", tag, "--repo", REPO, *map(str, paths))
        uploaded = cast(Release, api(endpoint))
        require(uploaded["draft"] and uploaded["tag_name"] == tag, "draft changed during upload")
        check_assets(uploaded, paths)
    except Exception:
        if cast(Release, api(endpoint))["draft"]:
            api(endpoint, "DELETE")
        raise
    # A timeout here can mean GitHub already published. Never delete that release.
    return cast(Release, api(endpoint, "PATCH", {"draft": False, "make_latest": "false"}))
