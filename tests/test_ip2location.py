"""Exercise the publisher with tiny dual-stack databases and a memory-only GitHub remote."""

import hashlib
import io
import json
import os
import stat
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPMessage
from pathlib import Path
from typing import TypedDict
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from ip2location import download
from ip2location.archive import EDITIONS, Edition, inspect_zip
from ip2location.publish import publisher
from publisher import github
from publisher.files import MANIFEST, Failure
from tests.fixtures import GitHubWorkspace, Workspace, mmdb

FIRST = datetime(2026, 12, 1, tzinfo=UTC)
MID = datetime(2026, 12, 15, tzinfo=UTC)
DAY = timedelta(days=1)
CITY = EDITIONS["city"]
ASN = EDITIONS["asn"]


class ArchiveOptions(TypedDict, total=False):
    """Changes to a valid ZIP fixture for each archive rejection case."""

    license: bool
    data: bytes
    extra: str | zipfile.ZipInfo


class Response(io.BytesIO):
    """An in-memory HTTP 200 response for download tests."""

    status = 200


def redirect(url: str, destination: str) -> HTTPError:
    """Build an HTTP 302 response with the same header type as urllib."""
    headers = HTTPMessage()
    headers["Location"] = destination
    return HTTPError(url, 302, "redirect", headers, None)


def archive(
    directory: Path,
    edition: Edition,
    build: datetime,
    *,
    license: bool = True,
    data: bytes | None = None,
    extra: str | zipfile.ZipInfo | None = None,
) -> Path:
    """Write a test ZIP with optional changes to its database, notices or members."""
    path = directory / edition.filename
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr(edition.filename[:-4], data or mmdb(edition.database, build))
        output.writestr("README.TXT", "Copyright Hexasoft Development Sdn. Bhd.")
        if license:
            output.writestr("LICENSE.TXT", "Attribution-ShareAlike 4.0 International")
        if extra is not None:
            output.writestr(extra, b"unexpected")
    return path


class ValidationTests(Workspace):
    """Check the files and redirects the publisher accepts from the vendor."""

    def test_reader_opens_both_editions(self) -> None:
        """Verify that each database retains its build time and digest after ZIP validation."""
        for edition in [ASN, CITY]:
            path = archive(self.source, edition, FIRST)
            record = inspect_zip(path, edition, MID)
            self.assertEqual(record.build_epoch, int(FIRST.timestamp()))
            self.assertEqual(record.mmdb_sha256, hashlib.sha256(mmdb(edition.database, FIRST)).hexdigest())

    def test_invalid_archives(self) -> None:
        """Reject unsafe files, missing notices, incorrect editions and invalid lookup results."""
        link = zipfile.ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        cases: list[ArchiveOptions] = [
            {"license": False},
            {"extra": "../escape"},
            {"extra": link},
            {"extra": "readme.txt"},
            {"extra": "other.mmdb"},
            {"data": b"corrupt"},
            {"data": mmdb(ASN.database, MID)},
            {"data": mmdb(CITY.database, MID + DAY)},
            {"data": mmdb(CITY.database, MID, version=4)},
            {"data": mmdb(CITY.database, MID, content={})},
            {"data": mmdb(CITY.database, MID, content={"location": {"latitude": "", "longitude": 0}})},
            {"data": mmdb(CITY.database, MID, content={"location": {"latitude": 0, "longitude": 9999}})},
        ]
        for options in cases:
            with self.subTest(options=options), self.assertRaises(Failure):
                inspect_zip(archive(self.source, CITY, FIRST, **options), CITY, MID)

    def test_invalid_asn(self) -> None:
        """Reject a database with the expected type but an invalid ASN."""
        data = mmdb(ASN.database, FIRST, content={"autonomous_system_number": 0})
        path = archive(self.source, ASN, FIRST, data=data)
        with self.assertRaisesRegex(Failure, "invalid ASN"):
            inspect_zip(path, ASN, FIRST)

    def test_tag_revisions_and_dates(self) -> None:
        """Increment revisions numerically and restart at one on the next UTC date."""
        tags = {"ip2location-2026.12.15.9", "ip2location-2026.12.15.10"}
        self.assertEqual(publisher.next_tag(tags, MID), "ip2location-2026.12.15.11")
        self.assertEqual(publisher.next_tag(tags, MID + DAY), "ip2location-2026.12.16.1")
        for bad in ("other-2026.12.15.1", "ip2location-2026.02.31.1", "ip2location-2026.12.15.0"):
            with self.assertRaises(Failure):
                publisher.tag_order(bad)

    @patch("publisher.files.build_opener")
    def test_rejects_unsafe_redirects(self, factory: MagicMock) -> None:
        """Stop before a second request can reach an untrusted host or forward the token."""
        opener = factory.return_value
        url = "https://www.ip2location.com/download?token=sensitive"
        for destination in [
            "http://download.ip2location.com/data",
            "https://example.com/",
            "https://download.ip2location.com/?token=sensitive",
            "https://download.ip2location.com/?TOKEN=different",
        ]:
            opener.open.reset_mock()
            opener.open.side_effect = redirect(url, destination)
            with self.assertRaises(Failure) as caught:
                download.download(url, self.source / "file", 20, {"download.ip2location.com"}, "sensitive")
            self.assertNotIn("sensitive", str(caught.exception))
            opener.open.assert_called_once()

    @patch("publisher.files.build_opener")
    def test_vendor_storage_redirect(self, factory: MagicMock) -> None:
        """Allow the storage host's temporary credentials without passing on the vendor token."""
        url = "https://ip2location.5d193fbd9b158504f07026ff6808d20f.r2.cloudflarestorage.com/archive"
        signed = url + "?X-Amz-Security-Token=temporary"
        stream = Response(b"fixture")
        opener = factory.return_value
        opener.open.side_effect = [redirect(url, signed), stream]
        target = self.source / CITY.filename
        download.download(
            "https://www.ip2location.com/download?token=secret", target, 20, download.VENDOR_HOSTS, "secret"
        )
        self.assertEqual(target.read_bytes(), b"fixture")
        self.assertEqual(opener.open.call_args.args[0], signed)

    @patch("publisher.files.build_opener")
    def test_vendor_quota_does_not_leak_secret_or_discard_other_edition(self, factory: MagicMock) -> None:
        """Keep the ASN download and hide the token when the City request hits a quota."""
        opener = factory.return_value
        secret = "test-key"
        stream = Response(b"ASN")
        opener.open.side_effect = [
            HTTPError("https://example.com/" + secret, 429, secret, HTTPMessage(), None),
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

    @patch("publisher.files.build_opener")
    def test_download_limit(self, factory: MagicMock) -> None:
        """Reject a response that exceeds the byte limit."""
        stream = Response(b"abcd")
        factory.return_value.open.return_value = stream
        with self.assertRaisesRegex(Failure, "exceeds limit"):
            download.download("https://example.com", self.source / "file", 3, set())


class PublisherTests(GitHubWorkspace):
    """Exercise release and feed updates against an in-memory GitHub repository."""

    @property
    def feed(self) -> bytes:
        """Return the exact bytes of the IP2Location feed."""
        return self.feeds["ip2location/" + MANIFEST]

    @feed.setter
    def feed(self, value: bytes) -> None:
        """Replace the feed bytes to simulate a change outside the publisher."""
        self.feeds["ip2location/" + MANIFEST] = value

    def setUp(self) -> None:
        """Start with two current archives, an empty repository and no network access."""
        super().setUp()
        archive(self.source, CITY, FIRST)
        archive(self.source, ASN, FIRST)

    def check(self, now: datetime = FIRST, *, write: bool = True) -> list[str]:
        """Run the IP2Location publisher at a fixed UTC time."""
        return self.run_publisher(publisher, now, write=write)

    def test_first_run_and_repeat(self) -> None:
        """Keep dry runs read-only and publish unchanged data only once."""
        self.assertEqual(self.check(write=False), [])
        self.assertFalse(self.releases)
        self.assertFalse(self.feeds)
        self.assertEqual(self.check(), [])
        original = self.feed
        self.assertEqual(self.check(), [])
        self.assertEqual(len(self.releases), 1)
        self.assertEqual(self.feed, original)
        self.assertEqual(original, self.assets["ip2location-2026.12.01.1", MANIFEST])

    def test_schedule_waits_for_manual_first_feed(self) -> None:
        """Check the downloads on schedule and publish updates after the first manual run."""
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            self.assertEqual(self.check(), [])
            self.assertFalse(self.releases)
            self.assertFalse(self.feeds)
            (self.source / ASN.filename).unlink()
            with self.assertRaisesRegex(Failure, "asn rejected"):
                self.check()

        archive(self.source, ASN, FIRST)
        self.assertEqual(self.check(), [])
        archive(self.source, CITY, MID)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            self.assertEqual(self.check(MID), [])
        self.assertEqual(self.updates, ["ip2location-2026.12.01.1", "ip2location-2026.12.15.1"])

    def test_first_feed_recovery_requires_manual_publication(self) -> None:
        """Keep the first release pending until a maintainer retries with Publish selected."""
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.check()
        self.fail_feed = False
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"), self.assertRaisesRegex(Failure, "Publish"):
            self.check()
        self.assertFalse(self.feeds)
        self.assertEqual(self.check(), [])
        self.assertEqual(self.updates, ["ip2location-2026.12.01.1"])
        self.assertEqual(len(self.releases), 1)

    def test_manifest_archive_digest(self) -> None:
        """Check each archive digest and reject the old ZIP field name."""
        self.check()
        for key, edition in EDITIONS.items():
            manifest = json.loads(self.feed)
            record = manifest[key]
            data = self.assets[manifest["tag"], edition.filename]
            self.assertEqual(record["archive_sha256"], hashlib.sha256(data).hexdigest())
            record["zip_sha256"] = record.pop("archive_sha256")
            with self.assertRaisesRegex(Failure, f"invalid {key} manifest record"):
                publisher.parse_manifest(json.dumps(manifest).encode())

    def test_incomplete_first_run(self) -> None:
        """Leave the feed empty if the first download lacks ASN."""
        (self.source / ASN.filename).unlink()
        with self.assertRaisesRegex(Failure, "asn"):
            self.check()
        self.assertFalse(self.releases)
        self.assertFalse(self.feeds)

    def test_cutoff_and_alert_are_independent(self) -> None:
        """Require both files on the release date and report any delay after 24 hours."""
        self.assertEqual(self.check(MID), [])
        self.assertFalse(self.releases)
        self.assertEqual(len(self.check(MID + DAY)), 2)
        self.assertFalse(self.releases)
        for edition in EDITIONS.values():
            archive(self.source, edition, MID - DAY)
        self.assertEqual(self.check(MID + DAY), [])
        self.assertTrue(self.feed)

    def test_city_advances_while_asn_is_corrupt_then_recovers(self) -> None:
        """Reuse the last verified ASN archive until the replacement passes validation."""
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

    def test_conflicts_and_regressions_leave_feed_in_place(self) -> None:
        """Reject older builds and changed data with an unchanged build time."""
        self.check()
        saved = self.feed
        archive(self.source, CITY, FIRST - DAY)
        archive(
            self.source,
            ASN,
            FIRST,
            data=mmdb(ASN.database, FIRST, content={"autonomous_system_number": 64497}),
        )
        self.assertEqual(len(self.check()), 2)
        self.assertEqual(self.feed, saved)

    def test_broken_previous_archive(self) -> None:
        """Stop publication if the fallback archive no longer matches its digest."""
        self.check()
        saved = self.feed
        self.assets[json.loads(saved)["tag"], ASN.filename] = b"corrupt"
        archive(self.source, CITY, MID)
        with self.assertRaisesRegex(Failure, "checksum"):
            self.check(MID)
        self.assertEqual(self.feed, saved)
        self.assertEqual(len(self.releases), 1)

    def test_bad_upload_cleans_up_draft(self) -> None:
        """Remove the draft when GitHub reports a different asset digest."""
        self.fail_upload = True
        with self.assertRaisesRegex(Failure, "uploaded assets"):
            self.check()
        self.assertFalse(self.releases)
        self.assertFalse(self.feeds)

    def test_first_public_download_failure_then_retry(self) -> None:
        """Recover the original release after a public download fails."""
        self.unavailable_asset = ASN.filename
        with self.assertRaisesRegex(Failure, "asset unavailable"):
            self.check()
        self.assertFalse(self.feeds)
        self.unavailable_asset = None
        self.check()
        self.assertTrue(self.feed)
        self.assertEqual(len(self.releases), 1)

    def test_retry_after_publication(self) -> None:
        """Advance the feed without creating another release after a failed write."""
        self.check()
        old = self.feed
        archive(self.source, CITY, MID)
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.check(MID)
        self.assertEqual(old, self.feed)
        self.fail_feed = False
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            self.assertEqual(self.check(MID), [])
        self.assertEqual(len(self.releases), 2)
        self.assertEqual(json.loads(self.feed)["tag"], "ip2location-2026.12.15.1")

    def test_recovery_reports_download_failures_and_publishes_new_data(self) -> None:
        """Report a missing City download even when recovery and the ASN update succeed."""
        self.fail_feed = True
        with self.assertRaises(Failure):
            self.check()
        self.fail_feed = False
        (self.source / CITY.filename).unlink()
        archive(self.source, ASN, FIRST + DAY)
        self.assertIn("city rejected", self.check(FIRST + DAY)[0])
        self.assertEqual(self.updates, ["ip2location-2026.12.01.1", "ip2location-2026.12.02.1"])

    def test_delayed_first_feed_requires_current_archives(self) -> None:
        """Keep an outdated release out of the first feed until both editions are current."""
        self.fail_feed = True
        with self.assertRaises(Failure):
            self.check()
        self.fail_feed = False
        archive(self.source, CITY, MID)
        self.assertEqual(self.check(MID + DAY), ["asn build overdue"])
        self.assertFalse(self.feeds)
        archive(self.source, ASN, MID)
        self.assertEqual(self.check(MID + DAY), [])
        self.assertEqual(self.updates, ["ip2location-2026.12.16.1"])

    def test_grace_period_does_not_clear_previous_alert(self) -> None:
        """Keep reporting a missed update during the next cycle's grace period."""
        archive(self.source, CITY, FIRST - 16 * DAY)
        self.assertEqual(self.check(MID), ["city build overdue"])
        self.assertFalse(self.feeds)

    def test_conflicting_feed_update(self) -> None:
        """Preserve a newer manifest if another writer updates the feed first."""
        self.feed = b"newer"
        with self.assertRaisesRegex(Failure, "feed changed"):
            github.update_feed("ip2location", b"old", b"candidate", "tag")
        self.assertEqual(self.feed, b"newer")

    def test_mutable_release_never_reaches_feed(self) -> None:
        """Reject a pending release that GitHub still allows maintainers to change."""
        self.unavailable_asset = ASN.filename
        with self.assertRaises(Failure):
            self.check()
        self.unavailable_asset = None
        self.releases["ip2location-2026.12.01.1"]["immutable"] = False
        with self.assertRaisesRegex(Failure, "immutable"):
            self.check()
        self.assertFalse(self.feeds)

    def test_changed_manifest_stops_before_publication(self) -> None:
        """Stop if the feed differs from its release manifest by even one byte."""
        self.check()
        self.feed = self.feed + b"\n"
        archive(self.source, CITY, MID)
        with self.assertRaisesRegex(Failure, "feed differs"):
            self.check(MID)
        self.assertEqual(len(self.releases), 1)

    def test_publishers_keep_separate_feeds_and_tags(self) -> None:
        """Keep tags and feeds separate when one provider name starts with another."""
        self.check()
        original = self.feed
        other = replace(
            publisher,
            provider="ip2location-lite",
            notes=lambda records: "Example provider",
        )
        self.assertEqual(self.run_publisher(other, FIRST), [])
        self.assertEqual(self.check(), [])
        second = self.feeds["ip2location-lite/" + MANIFEST]
        self.assertEqual(json.loads(second)["provider"], "ip2location-lite")
        self.assertIn("archive_sha256", json.loads(second)["city"])
        self.assertEqual(self.updates, ["ip2location-2026.12.01.1", "ip2location-lite-2026.12.01.1"])
        self.assertEqual(original, self.feed)
        with self.assertRaisesRegex(Failure, "invalid release manifest"):
            publisher.parse_manifest(second)
