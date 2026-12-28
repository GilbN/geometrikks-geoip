"""Create synthetic databases and simulate GitHub without credentials or network access."""

import base64
import hashlib
import io
import json
import os
import runpy
import sys
import unittest
from datetime import datetime
from http.client import HTTPMessage
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from publisher import github
from publisher.files import Failure
from publisher.mmdb import Database
from publisher.release import Publisher

type Field = str | int | list[Field] | dict[str, Field]


def encode(value: Field) -> bytes:
    """Encode just the short fields used in the single-node MMDB fixture."""
    if isinstance(value, str):
        raw = value.encode()
        if len(raw) > 28:
            raise ValueError("MMDB fixture strings cannot exceed 28 bytes")
        return bytes([0x40 + len(raw)]) + raw
    if isinstance(value, int):
        return b"\xc4" + value.to_bytes(4, "big")
    if isinstance(value, list):
        return b"\x00\x04"
    if len(value) > 28:
        raise ValueError("MMDB fixture maps cannot exceed 28 entries")
    return bytes([0xE0 + len(value)]) + b"".join(encode(key) + encode(field) for key, field in value.items())


def mmdb(
    database: Database, when: datetime, *, version: int = 6, content: dict[str, Field] | None = None
) -> bytes:
    """Build a single-node MMDB that returns the same record for IPv4 and IPv6."""
    metadata: dict[str, Field] = {
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": int(when.timestamp()),
        "database_type": database.database_type,
        "description": {},
        "languages": [],
        "ip_version": version,
        "node_count": 1,
        "record_size": 24,
    }
    if content is None:
        content = (
            {"location": {"latitude": 1, "longitude": 2}}
            if database.kind == "city"
            else {"autonomous_system_number": 64496}
        )
    # Each child points to the same record after the 16-byte separator.
    tree = b"\x00\x00\x11" * 2 + bytes(16)
    return tree + encode(content) + b"\xab\xcd\xefMaxMind.com" + encode(metadata)


class Response(io.BytesIO):
    """An in-memory HTTP 200 response for download tests."""

    status = 200


def redirect(url: str, destination: str) -> HTTPError:
    """Build an HTTP 302 response with the same header type as urllib."""
    headers = HTTPMessage()
    headers["Location"] = destination
    return HTTPError(url, 302, "redirect", headers, None)


class Workspace(unittest.TestCase):
    """A temporary download directory for each test."""

    def setUp(self) -> None:
        """Create the download directory and register cleanup even if the test fails."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)


class GitHubWorkspace(Workspace):
    """Run a publisher against an empty in-memory GitHub repository."""

    def setUp(self) -> None:
        """Intercept GitHub API calls, uploads and public downloads."""
        super().setUp()
        self.feeds: dict[str, bytes] = {}
        self.releases: dict[str, github.Release] = {}
        self.assets: dict[tuple[str, str], bytes] = {}
        self.fail_feed = False
        self.fail_upload = False
        self.unavailable_asset: str | None = None
        self.updates: list[str] = []
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"))
        self.enterContext(patch.object(github, "api", self.api))
        self.enterContext(patch.object(github, "gh", self.upload))
        self.enterContext(patch.object(github, "download", self.public))
        self.enterContext(patch("builtins.print"))

    def api(
        self,
        endpoint: str,
        method: str = "GET",
        fields: dict[str, str | bool] | None = None,
        *,
        paginate: bool = False,
    ) -> object:
        """Simulate GitHub release, tree and file operations, including failed feed writes."""
        fields = fields or {}
        if endpoint.startswith("releases?"):
            return list(self.releases.values())
        if endpoint.startswith("releases/tags/"):
            tag = endpoint.removeprefix("releases/tags/")
            if tag not in self.releases:
                raise Failure("release not found")
            return self.releases[tag]
        if endpoint.startswith("git/matching-refs"):
            return [{"ref": "refs/tags/" + tag} for tag in self.releases]
        if endpoint == "git/ref/heads/feeds":
            return {"object": {"sha": "tip"}}
        if endpoint == "git/trees/tip?recursive=1":
            tree = [
                {"path": path, "mode": "100644", "size": len(data), "sha": hashlib.sha256(data).hexdigest()}
                for path, data in self.feeds.items()
            ]
            return {"truncated": False, "tree": tree}
        for data in self.feeds.values():
            if endpoint == "git/blobs/" + hashlib.sha256(data).hexdigest():
                return {"content": base64.b64encode(data)}
        if endpoint.startswith("contents/"):
            path = endpoint.removeprefix("contents/")
            self.assertEqual(method, "PUT")
            self.assertEqual(fields["branch"], "feeds")
            old = self.feeds.get(path)
            self.assertEqual(fields.get("sha"), hashlib.sha256(old).hexdigest() if old else None)
            if self.fail_feed:
                raise Failure("branch moved")
            content = fields["content"]
            assert isinstance(content, str)
            self.feeds[path] = base64.b64decode(content)
            self.updates.append(json.loads(self.feeds[path])["tag"])
            return {}
        if endpoint == "releases":
            self.assertTrue(fields["draft"])
            self.assertEqual(fields["target_commitish"], "test-commit")
            self.assertEqual(method, "POST")
            tag = fields["tag_name"]
            assert isinstance(tag, str)
            self.assertNotIn(tag, self.releases)
            self.releases[tag] = github.Release(
                id=len(self.releases) + 1, tag_name=tag, draft=True, assets=[]
            )
            return self.releases[tag]
        for tag, release in self.releases.items():
            if endpoint == f"releases/{release['id']}":
                if method == "PATCH":
                    self.assertIs(fields["draft"], False)
                    self.assertEqual(fields["make_latest"], "false")
                    release.update(draft=False, immutable=True)
                if method == "DELETE":
                    self.assertTrue(release["draft"])
                    del self.releases[tag]
                return release
        self.fail(endpoint)

    def upload(self, command: str, operation: str, tag: str, flag: str, repo: str, *paths: str) -> None:
        """Store draft assets and report their digests as GitHub would after an upload."""
        self.assertEqual((command, operation, flag, repo), ("release", "upload", "--repo", github.REPO))
        for path in map(Path, paths):
            data = path.read_bytes()
            self.assets[tag, path.name] = data
            self.releases[tag]["assets"].append(
                {
                    "name": path.name,
                    "size": len(data),
                    "digest": "sha256:" + hashlib.sha256(data).hexdigest()
                    if not self.fail_upload
                    else "broken",
                }
            )

    def public(self, url: str, path: Path, limit: int, hosts: set[str]) -> None:
        """Serve assets only from published tags and simulate a failed download."""
        tag, name = url.split("/")[-2:]
        self.assertEqual(url, f"https://github.com/{github.REPO}/releases/download/{tag}/{name}")
        self.assertFalse(self.releases[tag]["draft"])
        if name == self.unavailable_asset:
            raise Failure("asset unavailable")
        path.write_bytes(self.assets[tag, name])

    def run_publisher(self, publisher: Publisher, now: datetime, *, write: bool = True) -> list[str]:
        """Run the publisher with a fresh directory for public downloads."""
        with TemporaryDirectory() as directory:
            return publisher.run(self.source, Path(directory), now, target="test-commit" if write else None)

    def check_cli_modes(self, module: str) -> None:
        """Run a provider entry point and check which arguments permit publication."""
        for mode, sha, success in (
            ("check", "test-commit", True),
            ("publish", "", False),
            ("publish", "test-commit", True),
            ("invalid", "", False),
        ):
            with (
                patch.dict(sys.modules),
                patch.dict(os.environ, GITHUB_SHA=sha),
                patch("sys.argv", [module, str(self.source), mode]),
                patch("publisher.release.Publisher.run", return_value=[]) as run,
                self.assertRaises(SystemExit) as caught,
            ):
                sys.modules.pop(module, None)
                runpy.run_module(module, run_name="__main__")
            self.assertEqual(caught.exception.code, not success)
            if success:
                self.assertEqual(run.call_args.kwargs["target"], sha if mode == "publish" else None)
            else:
                run.assert_not_called()
