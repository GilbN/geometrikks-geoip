"""Exercise the publisher with tiny dual-stack databases and a memory-only GitHub remote."""

import base64
import hashlib
import io
import json
import os
import stat
import unittest
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import download
import github_release as github
import publish
from archive import EDITIONS, MANIFEST, Failure, inspect_zip

FIRST = datetime(2026, 12, 1, tzinfo=UTC)
MID = datetime(2026, 12, 15, tzinfo=UTC)
DAY = timedelta(days=1)
CITY = EDITIONS["city"]
ASN = EDITIONS["asn"]


def encode(value):
    """Encode just the short fields used in the single-node MMDB fixture."""
    if isinstance(value, str):
        return bytes([0x40 + len(value)]) + value.encode()
    if isinstance(value, int):
        return b"\xc4" + value.to_bytes(4, "big")
    if isinstance(value, list):
        return b"\x00\x04"
    return bytes([0xE0 + len(value)]) + b"".join(encode(key) + encode(field) for key, field in value.items())


def mmdb(edition, when, *, version=6, content=None):
    metadata = {
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": int(when.timestamp()),
        "database_type": edition.database_type,
        "description": {},
        "languages": [],
        "ip_version": version,
        "node_count": 1,
        "record_size": 24,
    }
    if content is None:
        content = (
            {"location": {"latitude": 1, "longitude": 2}}
            if edition == CITY
            else {"autonomous_system_number": 64496}
        )
    # Each child points to the same record after the 16-byte separator.
    tree = b"\x00\x00\x11" * 2 + bytes(16)
    return tree + encode(content) + b"\xab\xcd\xefMaxMind.com" + encode(metadata)


def archive(directory, edition, build, *, license=True, data=None, extra=None):
    path = directory / edition.filename
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr(edition.filename[:-4], data or mmdb(edition, build))
        output.writestr("README.TXT", "Copyright Hexasoft Development Sdn. Bhd.")
        if license:
            output.writestr("LICENSE.TXT", "Attribution-ShareAlike 4.0 International")
        if extra is not None:
            output.writestr(extra, b"unexpected")
    return path


class Workspace(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)


class ValidationTests(Workspace):
    def test_reader_opens_both_editions(self):
        for edition in [ASN, CITY]:
            path = archive(self.source, edition, FIRST)
            record = inspect_zip(path, edition, MID)
            self.assertEqual(record["build_epoch"], int(FIRST.timestamp()))
            self.assertEqual(record["mmdb_sha256"], hashlib.sha256(mmdb(edition, FIRST)).hexdigest())

    def test_invalid_archives(self):
        link = zipfile.ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for options in [
            {"license": False},
            {"extra": "../escape"},
            {"extra": link},
            {"extra": "readme.txt"},
            {"extra": "other.mmdb"},
            {"data": b"corrupt"},
            {"data": mmdb(ASN, MID)},
            {"data": mmdb(CITY, MID + DAY)},
            {"data": mmdb(CITY, MID, version=4)},
            {"data": mmdb(CITY, MID, content={})},
        ]:
            with self.subTest(options=options), self.assertRaises(Failure):
                inspect_zip(archive(self.source, CITY, FIRST, **options), CITY, MID)

    def test_tag_revisions_and_dates(self):
        tags = {"ip2location-2026.12.15.9", "ip2location-2026.12.15.10"}
        self.assertEqual(publish.next_tag(tags, MID), "ip2location-2026.12.15.11")
        self.assertEqual(publish.next_tag(tags, MID + DAY), "ip2location-2026.12.16.1")
        for bad in ("other-2026.12.15.1", "ip2location-2026.02.31.1", "ip2location-2026.12.15.0"):
            with self.assertRaises((Failure, ValueError)):
                publish.tag_order(bad)

    @patch("download.build_opener")
    def test_redirects_and_quota_errors(self, factory):
        opener = factory.return_value
        url = "https://www.ip2location.com/download?token=sensitive"
        for status, destination in [
            (302, "http://download.ip2location.com/data"),
            (302, "https://example.com/"),
            (302, "https://download.ip2location.com/?token=sensitive"),
            (429, ""),
        ]:
            opener.open.reset_mock()
            opener.open.side_effect = HTTPError(url, status, url, {"Location": destination}, None)
            with self.assertRaises(Failure) as caught:
                download.download(url, self.source / "file", 20, {"download.ip2location.com"}, "sensitive")
            self.assertNotIn("sensitive", str(caught.exception))
            opener.open.assert_called_once()

    @patch("download.build_opener")
    def test_vendor_quota_does_not_leak_secret_or_discard_other_edition(self, factory):
        opener = factory.return_value
        secret = "test-key"
        stream = io.BytesIO(b"ASN")
        stream.status = 200
        opener.open.side_effect = [
            HTTPError("https://example.com/" + secret, 429, secret, {}, None),
            stream,
        ]
        with patch.dict(os.environ, IP2LOCATION_TOKEN=secret), patch("builtins.print") as logs:
            download.fetch_vendor(self.source)
        self.assertIn("HTTP 429", str(logs.call_args))
        self.assertNotIn(secret, str(logs.call_args))
        self.assertIn("file=DB11LITEMMDB", opener.open.call_args_list[0].args[0])
        self.assertIn("file=DBASNLITEMMDB", opener.open.call_args_list[1].args[0])
        self.assertFalse((self.source / CITY.filename).exists())
        self.assertEqual((self.source / ASN.filename).read_bytes(), b"ASN")

    @patch("download.build_opener")
    def test_download_limit(self, factory):
        stream = io.BytesIO(b"abcd")
        stream.status = 200
        factory.return_value.open.return_value = stream
        with self.assertRaisesRegex(Failure, "exceeds limit"):
            download.download("https://example.com", self.source / "file", 3, set())


class PublisherTests(Workspace):
    def setUp(self):
        super().setUp()
        self.feed = None
        self.releases = {}
        self.assets = {}
        self.fail_feed = False
        self.fail_upload = False
        self.fail_public = False
        self.enterContext(patch.dict(os.environ, GITHUB_SHA="test-commit"))
        self.enterContext(patch.object(github, "api", self.api))
        self.enterContext(patch.object(github, "gh", self.upload))
        self.enterContext(patch.object(github, "download", self.public))
        self.enterContext(patch("builtins.print"))
        archive(self.source, CITY, FIRST)
        archive(self.source, ASN, FIRST)

    def api(self, endpoint, method="GET", **fields):
        if endpoint.startswith("releases?"):
            return list(self.releases.values())
        if endpoint.startswith("git/matching-refs"):
            return [{"ref": "refs/tags/" + tag} for tag in self.releases]
        if endpoint == "git/ref/heads/feeds":
            return {"object": {"sha": "tip"}}
        if endpoint == "git/trees/tip?recursive=1":
            tree = [{"path": "other/manifest-v1.json"}]
            if self.feed:
                tree.append({"path": github.FEED, "mode": "100644", "size": len(self.feed), "sha": "old"})
            return {"truncated": False, "tree": tree}
        if endpoint == "git/blobs/old":
            return {"content": base64.b64encode(self.feed)}
        if endpoint == "contents/" + github.FEED:
            self.assertEqual(method, "PUT")
            self.assertEqual(fields["branch"], "feeds")
            self.assertEqual(fields.get("sha"), "old" if self.feed else None)
            if self.fail_feed:
                raise Failure("branch moved")
            self.feed = base64.b64decode(fields["content"])
            return {}
        if endpoint == "releases":
            self.assertTrue(fields["draft"])
            self.assertEqual(method, "POST")
            tag = fields["tag_name"]
            self.assertNotIn(tag, self.releases)
            self.releases[tag] = dict(fields, id=len(self.releases) + 1, assets=[])
            return self.releases[tag]
        for tag, release in self.releases.items():
            if endpoint == f"releases/{release['id']}":
                if method == "PATCH":
                    release.update(fields, immutable=True)
                if method == "DELETE":
                    self.assertTrue(release["draft"])
                    del self.releases[tag]
                return release
        self.fail(endpoint)

    def upload(self, command, operation, tag, flag, repo, *paths):
        self.assertEqual((command, operation, flag, repo), ("release", "upload", "--repo", github.REPO))
        for path in map(Path, paths):
            data = path.read_bytes()
            self.assets[tag, path.name] = data
            self.releases[tag]["assets"].append({
                "name": path.name,
                "size": len(data),
                "digest": "sha256:" + hashlib.sha256(data).hexdigest() if not self.fail_upload else "broken",
            })

    def public(self, url, path, limit, hosts):
        tag, name = url.split("/")[-2:]
        self.assertEqual(url, f"https://github.com/{github.REPO}/releases/download/{tag}/{name}")
        self.assertFalse(self.releases[tag]["draft"])
        if self.fail_public and name == ASN.filename:
            raise Failure("asset unavailable")
        path.write_bytes(self.assets[tag, name])

    def check(self, now=FIRST, *, write=True):
        with TemporaryDirectory() as directory:
            return publish.run(self.source, Path(directory), now, publish=write)

    def test_first_run_and_repeat(self):
        self.assertEqual(self.check(write=False), [])
        self.assertFalse(self.releases)
        self.assertIsNone(self.feed)
        self.assertEqual(self.check(), [])
        original = self.feed
        self.assertEqual(self.check(), [])
        self.assertEqual(len(self.releases), 1)
        self.assertEqual(self.feed, original)
        self.assertEqual(original, self.assets["ip2location-2026.12.01.1", MANIFEST])

    def test_incomplete_first_run(self):
        (self.source / ASN.filename).unlink()
        with self.assertRaisesRegex(Failure, "asn"):
            self.check()
        self.assertFalse(self.releases)
        self.assertIsNone(self.feed)

    def test_cutoff_and_alert_are_independent(self):
        self.assertEqual(self.check(MID), [])
        self.assertFalse(self.releases)
        self.assertEqual(len(self.check(MID + DAY)), 2)
        self.assertFalse(self.releases)
        for edition in EDITIONS.values():
            archive(self.source, edition, MID - DAY)
        self.assertEqual(self.check(MID + DAY), [])
        self.assertTrue(self.feed)

    def test_city_advances_while_asn_is_corrupt_then_recovers(self):
        self.check()
        first = json.loads(self.feed)
        archive(self.source, CITY, MID)
        (self.source / ASN.filename).write_bytes(b"corrupt")
        self.assertIn("asn rejected", self.check(MID)[0])
        second = json.loads(self.feed)
        self.assertEqual(first["asn"], second["asn"])
        self.assertEqual(self.assets[first["tag"], ASN.filename], self.assets[second["tag"], ASN.filename])
        archive(self.source, ASN, MID + DAY)
        self.assertEqual(self.check(MID + DAY), [])
        third = json.loads(self.feed)
        self.assertEqual(second["city"], third["city"])
        self.assertGreater(third["asn"]["build_epoch"], second["asn"]["build_epoch"])

    def test_conflicts_and_regressions_leave_feed_in_place(self):
        self.check()
        saved = self.feed
        archive(self.source, CITY, FIRST - DAY)
        archive(self.source, ASN, FIRST, data=mmdb(ASN, FIRST, content={"autonomous_system_number": 64497}))
        self.assertEqual(len(self.check()), 2)
        self.assertEqual(self.feed, saved)

    def test_broken_previous_archive(self):
        self.check()
        saved = self.feed
        self.assets[json.loads(saved)["tag"], ASN.filename] = b"corrupt"
        archive(self.source, CITY, MID)
        with self.assertRaisesRegex(Failure, "checksum"):
            self.check(MID)
        self.assertEqual(self.feed, saved)
        self.assertEqual(len(self.releases), 1)

    def test_bad_upload_cleans_up_draft(self):
        self.fail_upload = True
        with self.assertRaisesRegex(Failure, "uploaded assets"):
            self.check()
        self.assertFalse(self.releases)
        self.assertIsNone(self.feed)

    def test_first_public_download_failure_then_retry(self):
        self.fail_public = True
        with self.assertRaisesRegex(Failure, "asset unavailable"):
            self.check()
        self.assertIsNone(self.feed)
        self.fail_public = False
        self.check()
        self.assertTrue(self.feed)
        self.assertEqual(len(self.releases), 1)

    def test_retry_after_publication(self):
        self.check()
        old = self.feed
        archive(self.source, CITY, MID)
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.check(MID)
        self.assertEqual(old, self.feed)
        self.fail_feed = False
        self.assertEqual(self.check(MID), [])
        self.assertEqual(len(self.releases), 2)
        self.assertEqual(json.loads(self.feed)["tag"], "ip2location-2026.12.15.1")

    def test_conflicting_feed_update(self):
        self.feed = b"newer"
        with self.assertRaisesRegex(Failure, "feed changed"):
            github.update_feed(b"old", b"candidate", "tag")
        self.assertEqual(self.feed, b"newer")

    def test_mutable_release_never_reaches_feed(self):
        self.fail_public = True
        with self.assertRaises(Failure):
            self.check()
        self.fail_public = False
        self.releases["ip2location-2026.12.01.1"]["immutable"] = False
        with self.assertRaisesRegex(Failure, "immutable"):
            self.check()
        self.assertIsNone(self.feed)

    def test_changed_manifest_stops_before_publication(self):
        self.check()
        self.feed = self.feed + b"\n"
        archive(self.source, CITY, MID)
        with self.assertRaisesRegex(Failure, "feed differs"):
            self.check(MID)
        self.assertEqual(len(self.releases), 1)

    def test_other_provider_is_ignored(self):
        self.releases["another-provider"] = {"tag_name": "another-provider", "draft": False, "id": 1}
        self.check()
        self.assertTrue(json.loads(self.feed)["tag"].startswith(github.PREFIX))
