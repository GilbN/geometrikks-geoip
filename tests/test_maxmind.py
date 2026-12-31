"""Exercise GeoLite2 downloads, tar validation and publication without network access."""

import gzip
import hashlib
import io
import json
import os
import tarfile
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from http.client import HTTPMessage
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

from ip2location.archive import EDITIONS as IP_EDITIONS
from ip2location.publish import publisher as ip_publisher
from maxmind import cleanup, download
from maxmind.archive import EDITIONS, MIB, inspect_tar
from maxmind.publish import alert_cutoff, cutoff, publisher
from pages.build import build
from publisher import github
from publisher.files import MANIFEST, Failure
from tests.fixtures import GitHubWorkspace, Response, Workspace, mmdb, redirect
from tests.test_ip2location import archive as ip_archive

TUESDAY = datetime(2026, 12, 15, 18, tzinfo=UTC)
DAY = timedelta(days=1)
FEED = "maxmind/" + MANIFEST
CITY = "GeoLite2-City.tar.gz"
ASN = "GeoLite2-ASN.tar.gz"
CREDENTIALS = {"MAXMIND_ACCOUNT_ID": "123456", "MAXMIND_LICENSE_KEY": "test-secret"}
STORAGE = "https://" + download.STORAGE_HOST + "/archive"
SIGNED = STORAGE + "?X-Amz-Signature=temporary"
type Member = tuple[str, bytes, bytes]


def members(key: str, build: datetime) -> list[Member]:
    """Create the dated directory, notices and database for a synthetic tar file."""
    database = EDITIONS[key]
    name = database.database_type
    root = f"{name}_{build:%Y%m%d}"
    return [
        (root, b"", tarfile.DIRTYPE),
        (root + "/COPYRIGHT.txt", b"Copyright MaxMind, Inc.", tarfile.REGTYPE),
        (root + "/LICENSE.txt", b"MaxMind GeoLite license", tarfile.REGTYPE),
        (f"{root}/{name}.mmdb", mmdb(database, build), tarfile.REGTYPE),
    ]


def write_tar(path: Path, entries: list[Member]) -> None:
    """Write the supplied tar headers and contents, including malformed fixtures."""
    with tarfile.open(path, "w:gz") as output:
        for name, data, kind in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.type = kind
            output.addfile(info, io.BytesIO(data))


class ArchiveTests(Workspace):
    """Check the allowed tar layout and both layers of file validation."""

    def test_nested_archives(self) -> None:
        """Accept an implicit directory or a directory header and an optional README."""
        for key, name in (("city", CITY), ("asn", ASN)):
            path = self.source / name
            entries = members(key, TUESDAY)
            if key == "city":
                entries.append((entries[0][0] + "/README.txt", b"GeoLite", tarfile.REGTYPE))
            else:
                entries.pop(0)
            write_tar(path, entries)
            original = path.read_bytes()
            record = inspect_tar(path, key, TUESDAY)
            self.assertEqual(record.size, len(original))
            self.assertEqual(record.build_epoch, TUESDAY.timestamp())
            self.assertEqual(record.archive_sha256, hashlib.sha256(original).hexdigest())
            self.assertEqual(record.mmdb_sha256, hashlib.sha256(mmdb(EDITIONS[key], TUESDAY)).hexdigest())
            self.assertEqual(path.read_bytes(), original)

    def test_rejects_unexpected_members(self) -> None:
        """Reject duplicate paths, traversal, links, special files and extra databases."""
        path = self.source / CITY
        entries = members("city", TUESDAY)
        root = entries[0][0]
        extra = [
            *entries,
            *[
                (root + "/README.txt", b"", kind)
                for kind in (
                    tarfile.SYMTYPE,
                    tarfile.LNKTYPE,
                    tarfile.FIFOTYPE,
                    tarfile.CHRTYPE,
                    tarfile.GNUTYPE_SPARSE,
                )
            ],
            *[
                (name, b"x", tarfile.REGTYPE)
                for name in (
                    "../README.txt",
                    "/" + root + "/README.txt",
                    root + "/../README.txt",
                    root + "//README.txt",
                    root + "/sub/README.txt",
                    root + r"\README.txt",
                    root + "/license.txt",
                    root + "/other.mmdb",
                    "GeoLite2-City_20261214/README.txt",
                )
            ],
        ]
        for item in extra:
            with self.subTest(name=item[0], kind=item[2]), self.assertRaises(Failure):
                write_tar(path, [*entries, item])
                inspect_tar(path, "city", TUESDAY)

    def test_missing_or_wrong_members(self) -> None:
        """Require valid dates, MaxMind notices and the correct dual-stack database."""
        path = self.source / CITY
        entries = members("city", TUESDAY)
        for index in (1, 2, 3):
            with self.subTest(missing=index), self.assertRaises(Failure):
                write_tar(path, entries[:index] + entries[index + 1 :])
                inspect_tar(path, "city", TUESDAY)
        cases = [
            (1, b"another provider"),
            (2, b"unrelated"),
            (2, bytes(MIB + 1)),
            (3, b"invalid"),
            (3, mmdb(EDITIONS["asn"], TUESDAY)),
            (3, mmdb(EDITIONS["city"], TUESDAY + DAY)),
            (3, mmdb(EDITIONS["city"], TUESDAY, version=4)),
            (3, mmdb(EDITIONS["city"], TUESDAY, content={})),
        ]
        for index, data in cases:
            changed = entries.copy()
            changed[index] = (entries[index][0], data, tarfile.REGTYPE)
            with self.subTest(index=index, size=len(data)), self.assertRaises(Failure):
                write_tar(path, changed)
                inspect_tar(path, "city", TUESDAY)
        for folder in ("GeoLite2-City_20260231", "GeoLite2-ASN_20261215", "untrusted"):
            with self.subTest(folder=folder), self.assertRaises(Failure):
                write_tar(path, [(n.replace(entries[0][0], folder), d, t) for n, d, t in entries])
                inspect_tar(path, "city", TUESDAY)

    def test_limits_and_corruption(self) -> None:
        """Reject oversized payloads, invalid gzip checksums and hidden data after tar padding."""
        path = self.source / CITY
        write_tar(path, members("city", TUESDAY))
        for limit in ("ARCHIVE_LIMIT", "DATABASE_LIMIT"):
            with patch("maxmind.archive." + limit, 1), self.assertRaises(Failure):
                inspect_tar(path, "city", TUESDAY)
        original = path.read_bytes()
        for bad in (
            b"",
            b"not gzip",
            original[:-1],
            original + original,
            original + gzip.compress(bytes(MIB)),
        ):
            with self.assertRaises(Failure):
                path.write_bytes(bad)
                inspect_tar(path, "city", TUESDAY)


class DownloadTests(Workspace):
    """Mock HTTP responses and inspect every request and log message."""

    def setUp(self) -> None:
        """Keep all requests local and use synthetic credentials."""
        super().setUp()
        self.enterContext(patch.dict(os.environ, CREDENTIALS, clear=True))
        self.opener = self.enterContext(patch("publisher.files.build_opener")).return_value
        self.logs = self.enterContext(patch("builtins.print"))

    def test_basic_auth_only_on_initial_request(self) -> None:
        """Follow signed redirects with a fresh URL and no authentication header."""
        self.opener.open.side_effect = [
            redirect("city", SIGNED),
            Response(b"city"),
            redirect("asn", SIGNED),
            Response(b"asn"),
        ]
        download.fetch_vendor(self.source)
        calls = self.opener.open.call_args_list
        self.assertEqual(len(calls), 4)
        for index, name in ((0, "GeoLite2-City"), (2, "GeoLite2-ASN")):
            request = calls[index].args[0]
            self.assertIsInstance(request, Request)
            self.assertEqual(
                request.full_url,
                f"https://download.maxmind.com/geoip/databases/{name}/download?suffix=tar.gz",
            )
            auth = "Basic " + b64encode(b"123456:test-secret").decode()
            self.assertEqual(request.get_header("Authorization"), auth)
            self.assertNotIn("Authorization", request.headers)
            self.assertEqual(calls[index + 1].args[0], SIGNED)
        self.assertEqual((self.source / CITY).read_bytes(), b"city")
        self.assertEqual((self.source / ASN).read_bytes(), b"asn")
        self.logs.assert_not_called()

    def test_missing_credentials_stop_the_step(self) -> None:
        """Exit before the first request if either secret is missing or invalid."""
        for name, value in [
            ("MAXMIND_ACCOUNT_ID", ""),
            ("MAXMIND_ACCOUNT_ID", "bad:id"),
            ("MAXMIND_LICENSE_KEY", ""),
            ("MAXMIND_LICENSE_KEY", "  "),
        ]:
            with patch.dict(os.environ, {name: value}), self.assertRaises(Failure):
                download.fetch_vendor(self.source)
        self.opener.open.assert_not_called()

    def test_redirect_rejection(self) -> None:
        """Reject downgrades, other hosts, credentials and reflected secrets before a second request."""
        for location in (
            STORAGE.replace("https:", "http:"),
            "https://example.org/",
            "https://download.maxmind.com/",
            STORAGE.replace("https://", "https://user@"),
            STORAGE + "?key=test%2Dsecret",
            STORAGE + "?account_id=123456",
            STORAGE + "?LICENSE_KEY=different",
            STORAGE + "?auth=" + b64encode(b"123456:test-secret").decode(),
            STORAGE.replace("/archive", ":443/archive"),
            "https://[bad",
        ):
            self.opener.open.reset_mock()
            self.opener.open.side_effect = [redirect("city", location), Response(b"asn")]
            download.fetch_vendor(self.source)
            self.assertEqual(self.opener.open.call_count, 2)
            self.assertFalse((self.source / CITY).exists())
            self.assertNotIn(location, str(self.logs.call_args))
            self.assertNotIn("test-secret", str(self.logs.call_args))

    def test_errors_do_not_leak_or_leave_partial_files(self) -> None:
        """Remove a failed download and keep the other edition even after a quota error."""
        (self.source / CITY).write_bytes(b"stale")
        for error in (HTTPError(SIGNED, 429, "test-secret", HTTPMessage(), None), OSError(SIGNED)):
            self.opener.open.side_effect = [redirect("city", SIGNED), error, Response(b"asn")]
            download.fetch_vendor(self.source)
            self.assertFalse((self.source / CITY).exists())
            self.assertEqual((self.source / ASN).read_bytes(), b"asn")
            self.assertNotIn("temporary", str(self.logs.call_args))
            self.assertNotIn("test-secret", str(self.logs.call_args))
        with patch("maxmind.download.ARCHIVE_LIMIT", 2):
            self.opener.open.side_effect = [Response(b"too large"), Response(b"ok")]
            download.fetch_vendor(self.source)
        self.assertFalse((self.source / CITY).exists())
        self.assertEqual((self.source / ASN).read_bytes(), b"ok")


class PublicationTests(GitHubWorkspace):
    """Run both providers against the same in-memory repository."""

    def setUp(self) -> None:
        """Start with a matching City and ASN pair for Tuesday."""
        super().setUp()
        for key, name in publisher.filenames.items():
            write_tar(self.source / name, members(key, TUESDAY))

    def test_schedule_boundaries(self) -> None:
        """Check each weekday and both Eastern offsets at the Tuesday deadline."""
        for offset, city, asn in [
            (0, 0, 0),
            (1, 0, 1),
            (2, 0, 2),
            (3, 3, 3),
            (4, 3, 3),
            (5, 3, 3),
            (6, 3, 6),
        ]:
            now = TUESDAY + offset * DAY
            for key, day in (("city", city), ("asn", asn)):
                build = TUESDAY.replace(hour=0) + day * DAY
                self.assertEqual(cutoff(key, now), build.timestamp())
                self.assertEqual(alert_cutoff(key, now + DAY), build.timestamp())
        for midnight in (datetime(2026, 7, 8, 4, tzinfo=UTC), datetime(2026, 12, 16, 5, tzinfo=UTC)):
            before = midnight - timedelta(seconds=1)
            due = (midnight - DAY).replace(hour=0)
            for key, gap in (("city", 4), ("asn", 1)):
                self.assertEqual(alert_cutoff(key, before), (due - gap * DAY).timestamp())
                self.assertEqual(alert_cutoff(key, midnight), due.timestamp())

    def test_first_pair_and_late_updates(self) -> None:
        """Wait for both builds, then report only the missed Thursday ASN update."""
        write_tar(self.source / CITY, members("city", TUESDAY - 4 * DAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY), [])
        self.assertFalse(self.releases)
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), ["city build overdue"])
        self.assertFalse(self.feeds)
        write_tar(self.source / CITY, members("city", TUESDAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        self.assertFalse(self.feeds)
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        self.assertEqual(self.updates, ["maxmind-2026.12.16.1"])
        self.assertEqual(self.run_publisher(publisher, TUESDAY + 3 * DAY), ["asn build overdue"])

    def test_manifest_and_repeat(self) -> None:
        """Verify the exact public manifest, archive hashes, attribution and repeated runs."""
        self.assertEqual(self.run_publisher(publisher, TUESDAY, write=False), [])
        self.assertFalse(self.releases)
        self.assertFalse(self.feeds)
        self.assertEqual(self.run_publisher(publisher, TUESDAY), [])
        self.assertEqual(self.run_publisher(publisher, TUESDAY), [])
        tag = "maxmind-2026.12.15.1"
        self.assertEqual(self.updates, [tag])
        self.assertEqual(self.feeds[FEED], self.assets[tag, MANIFEST])
        manifest = json.loads(self.feeds[FEED])
        self.assertEqual(manifest["provider"], "maxmind")
        self.assertEqual(manifest["tag"], tag)
        notes = publisher.notes(publisher.parse_manifest(self.feeds[FEED]).records)
        self.assertIn("MaxMind", notes)
        self.assertIn("By downloading or using these databases, you agree", notes)
        self.assertIn("https://www.maxmind.com/en/geolite/eula", notes)
        for key, name in (("city", CITY), ("asn", ASN)):
            archive = (self.source / name).read_bytes()
            self.assertEqual(self.assets[tag, name], archive)
            self.assertEqual(manifest[key]["archive_sha256"], hashlib.sha256(archive).hexdigest())
            self.assertIn(EDITIONS[key].database_type + " built 2026-12-15 18:00 UTC", notes)

    def test_verified_reuse_and_recovery(self) -> None:
        """Reject corrupt fallback data, then recover a pending ASN update with the verified City file."""
        self.run_publisher(publisher, TUESDAY)
        first = self.updates[0]
        old = self.feeds[FEED]
        (self.source / CITY).unlink()
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        city = self.assets[first, CITY]
        self.assets[first, CITY] = b"corrupt"
        with self.assertRaisesRegex(Failure, "checksum"):
            self.run_publisher(publisher, TUESDAY + DAY)
        self.assets[first, CITY] = city
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.run_publisher(publisher, TUESDAY + DAY)
        self.assertEqual(self.feeds[FEED], old)
        self.fail_feed = False
        with self.assertRaisesRegex(Failure, "pending release"):
            self.run_publisher(publisher, TUESDAY + DAY, write=False)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            errors = self.run_publisher(publisher, TUESDAY + DAY)
        self.assertEqual(errors, ["city rejected (download unavailable)"])
        second = "maxmind-2026.12.16.1"
        self.assertEqual(self.updates, [first, second])
        self.assertEqual(self.assets[second, CITY], city)
        self.assertEqual(self.feeds[FEED], self.assets[second, MANIFEST])
        previous = publisher.parse_manifest(old)
        recovered = publisher.parse_manifest(self.feeds[FEED])
        self.assertEqual(recovered.records["city"], previous.records["city"])
        self.assertGreater(recovered.records["asn"].build_epoch, previous.records["asn"].build_epoch)

    def test_download_links_follow_release_tag(self) -> None:
        """Update both archive links when only ASN advances and reject a stale City link."""
        self.run_publisher(publisher, TUESDAY)
        first = json.loads(self.feeds[FEED])
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        second = json.loads(self.feeds[FEED])
        for manifest, tag in ((first, "maxmind-2026.12.15.1"), (second, "maxmind-2026.12.16.1")):
            for key, name in (("city", CITY), ("asn", ASN)):
                self.assertEqual(
                    manifest[key]["download_url"],
                    f"https://github.com/GilbN/geometrikks-geoip/releases/download/{tag}/{name}",
                )
        second["city"]["download_url"] = first["city"]["download_url"]
        with self.assertRaisesRegex(Failure, "invalid city manifest record"):
            publisher.parse_manifest(json.dumps(second).encode())

    def test_pages_with_both_providers(self) -> None:
        """Verify both public manifests, all four downloads and the MaxMind update windows."""
        for edition in IP_EDITIONS.values():
            ip_archive(self.source, edition, TUESDAY)
        self.assertEqual(self.run_publisher(ip_publisher, TUESDAY), [])
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        source = self.source / "feeds"
        output = self.source / "site"
        for path, raw in self.feeds.items():
            feed = source / path
            feed.parent.mkdir(parents=True)
            feed.write_bytes(raw)
        build(source, output)
        html = (output / "index.html").read_text()
        for provider in ("ip2location", "maxmind"):
            path = f"{provider}/{MANIFEST}"
            raw = self.feeds[path]
            self.assertEqual((output / path).read_bytes(), raw)
            section = html.split(f'<section aria-labelledby="{provider}">', 1)[1].split("</section>", 1)[0]
            self.assertIn(f'href="{path}"', section)
            notice = Path(__file__).parents[1] / provider / "notice.html"
            self.assertIn(notice.read_text(encoding="utf-8").strip(), section)
            if provider == "maxmind":
                acceptance = section.index("By downloading or using these databases, you agree")
                self.assertLess(acceptance, section.index(f'href="{path}"'))
                self.assertLess(acceptance, section.index('class="download"'))
            manifest = json.loads(raw)
            for key in ("city", "asn"):
                row = section.split(f'<article class="{key}"', 1)[1].split("</article>", 1)[0]
                self.assertIn(f'href="{manifest[key]["download_url"]}"', row)
                for field in ("archive_sha256", "mmdb_sha256"):
                    self.assertIn(f"<code>{manifest[key][field]}</code>", section)
                if provider == "maxmind":
                    self.assertIn('href="https://www.maxmind.com/en/geolite/eula"', section)
                    due = 18 if key == "city" else 17
                    self.assertIn(f'data-due="2026-12-{due}T05:00:00+00:00"', row)
                    self.assertIn(f'data-late="2026-12-{due + 1}T05:00:00+00:00"', row)

    def test_pending_first_pair_expires(self) -> None:
        """Recheck both deadlines after a public download failure before creating the first feed."""
        self.unavailable_asset = ASN
        with self.assertRaisesRegex(Failure, "asset unavailable"):
            self.run_publisher(publisher, TUESDAY)
        self.unavailable_asset = None
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"), self.assertRaisesRegex(Failure, "Publish"):
            self.run_publisher(publisher, TUESDAY)
        self.assertFalse(self.feeds)
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        self.assertFalse(self.feeds)
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        self.assertEqual(self.updates, ["maxmind-2026.12.16.1"])

    def test_ip2location_coexistence(self) -> None:
        """Keep independent tags and feeds even when both vendors use the same MMDB types."""
        for edition in IP_EDITIONS.values():
            ip_archive(self.source, edition, TUESDAY)
        self.run_publisher(ip_publisher, TUESDAY)
        original = self.feeds["ip2location/" + MANIFEST]
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            self.assertEqual(self.run_publisher(publisher, TUESDAY), [])
            self.assertEqual(list(self.releases), ["ip2location-2026.12.15.1"])
            self.assertNotIn(FEED, self.feeds)
            (self.source / ASN).unlink()
            with self.assertRaisesRegex(Failure, "asn rejected"):
                self.run_publisher(publisher, TUESDAY)
        write_tar(self.source / ASN, members("asn", TUESDAY))
        self.run_publisher(publisher, TUESDAY)
        self.run_publisher(ip_publisher, TUESDAY)
        self.assertEqual(self.updates, ["ip2location-2026.12.15.1", "maxmind-2026.12.15.1"])
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule"):
            self.assertEqual(self.run_publisher(publisher, TUESDAY + DAY), [])
        self.assertEqual(self.updates[-1], "maxmind-2026.12.16.1")
        self.assertEqual(self.feeds["ip2location/" + MANIFEST], original)
        with self.assertRaisesRegex(Failure, "invalid release manifest"):
            publisher.parse_manifest(original)
        with self.assertRaisesRegex(Failure, "invalid release manifest"):
            ip_publisher.parse_manifest(self.feeds[FEED])

    def test_cli_modes(self) -> None:
        """Check how the MaxMind entry point handles check and publish arguments."""
        self.check_cli_modes("maxmind.publish")


class RetentionTests(GitHubWorkspace):
    """Exercise MaxMind expiry and separate release and tag deletion in memory."""

    def setUp(self) -> None:
        """Publish a complete pair and keep track of any tags left after release deletion."""
        super().setUp()
        self.orphans: set[str] = set()
        self.tag_failures = 0
        self.pair(TUESDAY)
        self.first = self.updates[0]

    def pair(self, build: datetime) -> None:
        """Publish both editions with the same build time."""
        for key, name in publisher.filenames.items():
            write_tar(self.source / name, members(key, build))
        self.assertEqual(self.run_publisher(publisher, build), [])

    def api(
        self,
        endpoint: str,
        method: str = "GET",
        fields: dict[str, str | bool] | None = None,
        *,
        paginate: bool = False,
    ) -> object:
        """Simulate the two GitHub deletes and keep tag refs independent of release assets."""
        if endpoint == "releases" and method == "POST":
            # The shared fixture counts releases, which can reuse a live ID after deletion.
            next_id = max((r["id"] for r in self.releases.values()), default=0) + 1
            result = super().api(endpoint, method, fields)
            assert isinstance(result, dict)
            result["id"] = next_id
            return result
        if method == "DELETE" and endpoint.startswith("releases/"):
            (tag,) = [t for t, r in self.releases.items() if endpoint == f"releases/{r['id']}"]
            self.assertTrue(self.releases[tag]["immutable"])
            self.assertNotEqual(publisher.parse_manifest(self.feeds[FEED]).tag, tag)
            self.orphans.add(tag)
            del self.releases[tag]
            for asset in list(self.assets):
                if asset[0] == tag:
                    del self.assets[asset]
            return None
        if endpoint.startswith("git/matching-refs/tags/"):
            prefix = endpoint.removeprefix("git/matching-refs/tags/")
            return [
                {"ref": "refs/tags/" + tag}
                for tag in self.orphans | self.releases.keys()
                if tag.startswith(prefix)
            ]
        if method == "DELETE" and endpoint.startswith("git/refs/tags/"):
            if self.tag_failures:
                self.tag_failures -= 1
                raise Failure("temporary tag failure")
            self.orphans.remove(endpoint.removeprefix("git/refs/tags/"))
            return None
        return super().api(endpoint, method, fields, paginate=paginate)

    def test_expired_download_and_fallback(self) -> None:
        """Reject an expired City download even when it is newer than the fallback."""
        now = TUESDAY + 26 * DAY
        write_tar(self.source / CITY, members("city", TUESDAY + DAY))
        write_tar(self.source / ASN, members("asn", now))
        with self.assertRaisesRegex(Failure, "city build reached"):
            self.run_publisher(publisher, now)
        self.assertEqual(list(self.releases), [self.first])
        (self.source / CITY).unlink()
        with self.assertRaisesRegex(Failure, "city build reached"):
            self.run_publisher(publisher, now + 10 * DAY)
        self.assertEqual(self.updates, [self.first])
        self.assertEqual(list(self.releases), [self.first])
        self.pair(now + 10 * DAY)

    def test_same_day_expiry_leaves_tag_available_for_replacement(self) -> None:
        """Block a near-expiry fallback before a failed feed write can strand today's tag."""
        limit = TUESDAY + 25 * DAY
        morning = limit.replace(hour=6)
        write_tar(self.source / ASN, members("asn", morning))
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "city build expires"):
            self.run_publisher(publisher, morning)
        self.fail_feed = False
        self.assertEqual(list(self.releases), [self.first])
        self.assertTrue(cleanup.cleanup(limit, apply=True))
        self.pair(limit + timedelta(hours=1))
        self.assertEqual(self.updates[-1], "maxmind-2027.01.09.1")

    def test_expiry_during_job_across_midnight(self) -> None:
        """Reject a build that would expire after midnight but before the job times out."""
        build = TUESDAY.replace(hour=0, minute=5)
        limit = build + 25 * DAY
        path = self.source / CITY
        write_tar(path, members("city", build))
        publisher.inspect(path, "city", limit - timedelta(minutes=21))
        with self.assertRaisesRegex(Failure, "city build expires"):
            publisher.inspect(path, "city", limit - timedelta(minutes=19))

    def test_cleanup_uses_each_build_and_preserves_other_providers(self) -> None:
        """Expire both copies of City, including the one in a newer release with fresh ASN."""
        for edition in IP_EDITIONS.values():
            ip_archive(self.source, edition, TUESDAY)
        self.run_publisher(ip_publisher, TUESDAY)
        ip_tag = self.updates[-1]
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.run_publisher(publisher, TUESDAY + DAY)
        reused = self.updates[-1]
        self.pair(TUESDAY + 2 * DAY)
        latest = self.updates[-1]
        snapshot = self.feeds.copy()
        limit = TUESDAY + 25 * DAY
        self.assertEqual(cleanup.cleanup(limit - timedelta(seconds=1), apply=True), [])
        self.assertEqual(cleanup.cleanup(limit), [])
        self.assertEqual(set(self.releases), {ip_tag, self.first, reused, latest})
        self.tag_failures = 1
        self.assertEqual(cleanup.cleanup(limit, apply=True), [])
        self.assertEqual(self.tag_failures, 0)
        self.assertFalse(self.orphans)
        self.assertEqual(set(self.releases), {ip_tag, latest})
        self.assertEqual(self.feeds, snapshot)
        self.assertEqual(cleanup.cleanup(limit, apply=True), [])
        self.pair(limit + DAY)

    def test_interrupted_tag_deletion(self) -> None:
        """A leftover tag blocks publication but lets cleanup remove other expired releases."""
        self.pair(TUESDAY + DAY)
        self.pair(TUESDAY + 2 * DAY)
        active = self.updates[-1]
        self.tag_failures = 2
        errors = cleanup.cleanup(TUESDAY + 25 * DAY, apply=True)
        self.assertIn(f"remaining tag for deleted release {self.first}", errors[0])
        self.assertEqual(self.orphans, {self.first})
        now = TUESDAY + 27 * DAY
        errors = cleanup.cleanup(now, apply=True)
        self.assertIn("URGENT", errors[0])
        self.assertIn(f"Tag {self.first} has no published release. Check it before publishing.", errors)
        self.assertEqual(list(self.releases), [active])
        self.assertEqual(self.orphans, {self.first})
        with self.assertRaisesRegex(Failure, "tag without a published release"):
            self.run_publisher(publisher, now)
        self.assertEqual(self.feeds[FEED], self.assets[active, MANIFEST])

    def test_expired_feed_alert(self) -> None:
        """Keep a feed with expired ASN online, remove history and alert until replacement."""
        write_tar(self.source / CITY, members("city", TUESDAY + DAY))
        self.run_publisher(publisher, TUESDAY + DAY)
        tag = self.updates[-1]
        now = TUESDAY + 25 * DAY
        for _ in range(2):
            errors = cleanup.cleanup(now, apply=True)
            self.assertEqual(len(errors), 1)
            self.assertIn("URGENT", errors[0])
            self.assertIn("expired asn", errors[0])
            self.assertEqual(list(self.releases), [tag])
            self.assertEqual(self.feeds[FEED], self.assets[tag, MANIFEST])
        self.pair(now)
        self.assertEqual(cleanup.cleanup(now, apply=True), [])
        self.assertNotIn(tag, self.releases)

    def test_invalid_tag_does_not_hide_expiry(self) -> None:
        """Keep urgent alerts and continue verified cleanup without printing an invalid tag."""
        self.pair(TUESDAY + DAY)
        bad = "maxmind-untrusted"
        self.releases[bad] = github.Release(id=100, tag_name=bad, draft=False, immutable=True, assets=[])
        errors = cleanup.cleanup(TUESDAY + 26 * DAY, apply=True)
        self.assertIn("invalid release tag", errors)
        self.assertNotIn(bad, str(errors))
        self.assertEqual(sum("URGENT" in error for error in errors), 2)
        self.assertEqual(set(self.releases), {bad, self.updates[-1]})

    def test_expired_pending_release(self) -> None:
        """Prevent stale recovery before cleanup and allow fresh publication afterwards."""
        write_tar(self.source / ASN, members("asn", TUESDAY + DAY))
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.run_publisher(publisher, TUESDAY + DAY)
        self.fail_feed = False
        now = TUESDAY + 25 * DAY
        with self.assertRaisesRegex(Failure, "city build reached"):
            self.run_publisher(publisher, now)
        self.assertEqual(self.updates, [self.first])
        self.assertTrue(cleanup.cleanup(now, apply=True))
        self.assertEqual(list(self.releases), [self.first])
        self.pair(now)

    def test_cleanup_rechecks_before_deleting(self) -> None:
        """Refuse deletion on corrupt assets, a changed feed or a mutable release."""
        self.pair(TUESDAY + DAY)
        now = TUESDAY + 25 * DAY
        with patch.dict(self.assets, {(self.first, ASN): b"corrupt"}):
            self.assertIn("checksum", cleanup.cleanup(now, apply=True)[0])
        with patch.dict(self.releases[self.first], immutable=False):
            self.assertIn("immutable", cleanup.cleanup(now, apply=True)[0])
        with patch.dict(self.assets, {(self.updates[-1], MANIFEST): b"wrong manifest"}):
            self.assertIn("feed differs", cleanup.cleanup(now, apply=True)[0])
        with patch.object(github, "read_feed", side_effect=[(self.feeds[FEED], "old"), (None, None)]):
            self.assertIn("feed changed", cleanup.cleanup(now, apply=True)[0])
        self.assertIn(self.first, self.releases)
        self.assertFalse(self.orphans)

    def test_cleanup_cli_permissions(self) -> None:
        """Allow previews locally and restrict cleanup to scheduled upstream runs on main."""
        env = {
            "GITHUB_REPOSITORY": github.REPO,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "schedule",
        }
        with patch("maxmind.cleanup.cleanup", return_value=[]) as run:
            with patch("sys.argv", ["cleanup"]), self.assertRaises(SystemExit) as result:
                cleanup.main()
            self.assertEqual(result.exception.code, 0)
            self.assertFalse(run.call_args.kwargs["apply"])
            run.reset_mock()
            for key in env:
                with (
                    patch.dict(os.environ, {**env, key: "other"}),
                    patch("sys.argv", ["cleanup", "--apply"]),
                    self.assertRaises(SystemExit) as result,
                ):
                    cleanup.main()
                self.assertEqual(result.exception.code, 1)
                run.assert_not_called()
            with (
                patch.dict(os.environ, env),
                patch("sys.argv", ["cleanup", "--apply"]),
                patch("builtins.print") as log,
                self.assertRaises(SystemExit) as result,
            ):
                run.return_value = ["URGENT: expired city"]
                cleanup.main()
            self.assertEqual(result.exception.code, 1)
            log.assert_called_once_with("::error::URGENT: expired city")
            self.assertTrue(run.call_args.kwargs["apply"])
