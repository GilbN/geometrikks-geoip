"""Check shared downloads and edition schedules with synthetic data."""

import io
import json
import tarfile
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.request import Request

from publisher.files import MANIFEST, Failure, Record, download
from publisher.mmdb import Database
from publisher.release import Publisher
from tests.fixtures import GitHubWorkspace, Response, Workspace, mmdb, redirect

NOW = datetime(2026, 12, 15, tzinfo=UTC)
DAY = timedelta(days=1)
DATABASES = {"city": Database("Example-City", "city"), "asn": Database("Example-ASN", "asn")}
MAX_AGE = {"city": 7 * DAY, "asn": DAY}


def inspect(path: Path, key: str, now: datetime) -> Record:
    """Read the single MMDB from a test archive and check its records."""
    with tarfile.open(path, "r:gz") as archive:
        member = archive.extractfile(f"data/{key}.mmdb")
        assert member is not None
        with member:
            return DATABASES[key].inspect(path, member.read(), now)


example = Publisher(
    provider="example",
    filenames={key: f"{key}.tar.gz" for key in DATABASES},
    archive_limit=1024 * 1024,
    inspect=inspect,
    cutoff=lambda key, now: (now - MAX_AGE[key]).timestamp(),
    alert_cutoff=lambda key, now: (now - MAX_AGE[key] - DAY).timestamp(),
    notes=lambda records: "Example provider",
)


class DownloadTests(Workspace):
    """Check authenticated requests without contacting a vendor."""

    @patch("publisher.files.build_opener")
    def test_authorization_stays_on_first_request(self, factory: MagicMock) -> None:
        """Follow relative and absolute redirects without sending the original header."""
        request = Request("https://vendor.test/files/archive")
        request.add_unredirected_header("Authorization", "Basic " + b64encode(b"123456:fixture-key").decode())
        signed = "https://storage.test/1234567/file?signature=abc123456def"
        opener = factory.return_value
        opener.open.side_effect = [
            redirect(request.full_url, "latest"),
            redirect("https://vendor.test/files/latest", signed),
            Response(b"archive"),
        ]
        path = self.source / "download"
        download(request, path, 10, {"vendor.test", "storage.test"})
        self.assertEqual(
            [call.args[0] for call in opener.open.call_args_list],
            [request, "https://vendor.test/files/latest", signed],
        )
        self.assertEqual(path.read_bytes(), b"archive")

    @patch("publisher.files.build_opener")
    def test_rejects_credentials_in_redirects(self, factory: MagicMock) -> None:
        """Reject reflected credentials and vendor query fields even on later redirects."""
        request = Request("https://vendor.test/file")
        request.add_unredirected_header("Authorization", "Bearer encoded")
        storage = "https://storage.test/file"
        opener = factory.return_value
        for query in ("auth=%65ncoded", "Authorization=other", "API_KEY=other", "key=secret"):
            opener.open.reset_mock()
            opener.open.side_effect = [
                redirect(request.full_url, storage),
                redirect(storage, storage + "?" + query),
            ]
            with self.subTest(query=query), self.assertRaisesRegex(Failure, "^unsafe redirect$"):
                download(
                    request,
                    self.source / "file",
                    10,
                    {"storage.test"},
                    "secret",
                    credential_fields=("api_key",),
                )
            self.assertEqual(opener.open.call_count, 2)

    @patch("publisher.files.build_opener")
    def test_redirect_cannot_move_credentials_to_another_field_or_path(self, factory: MagicMock) -> None:
        """Reject Basic credentials and query values even when the redirect changes their names."""
        url = "https://vendor.test/file?Api_Key=one%2Btwo&api_key=three+four"
        request = Request(url)
        credentials = b64encode(b"123456:fixture:key").decode()
        request.add_unredirected_header("Authorization", f"Basic {credentials}")
        opener = factory.return_value
        for initial, location in (
            (url, "/one%2Btwo/archive"),
            (request, "/file?alias=three+four"),
            (request, "/file?ref=other&ref=12345%36"),
            (request, "/%3123456/archive"),
            (request, "/file?alias=fixture%3Akey"),
            (request, f"/file?alias={credentials}"),
        ):
            with self.subTest(location=location):
                opener.open.reset_mock()
                opener.open.side_effect = [
                    redirect(url, "https://storage.test" + location),
                    Response(b"archive"),
                ]
                with self.assertRaisesRegex(Failure, "^unsafe redirect$"):
                    download(
                        initial, self.source / "file", 10, {"storage.test"}, credential_fields=("api_key",)
                    )
                opener.open.assert_called_once()


class ScheduleTests(GitHubWorkspace):
    """Check the first release and overdue alerts against each edition's schedule."""

    def write_archive(self, key: str, build: datetime) -> None:
        """Write a compressed tar archive with a nested database."""
        data = mmdb(DATABASES[key], build)
        entry = tarfile.TarInfo(f"data/{key}.mmdb")
        entry.size = len(data)
        with tarfile.open(self.source / example.filenames[key], "w:gz") as archive:
            archive.addfile(entry, io.BytesIO(data))

    def test_first_feed_and_overdue_alerts(self) -> None:
        """Wait for fresh ASN data, then accept an older City build and alert only for ASN."""
        self.write_archive("city", NOW - 4 * DAY)
        self.write_archive("asn", NOW - 2 * DAY)
        self.assertEqual(self.run_publisher(example, NOW), [])
        self.assertFalse(self.releases)
        self.write_archive("asn", NOW)
        self.assertEqual(self.run_publisher(example, NOW), [])
        feed = self.feeds["example/" + MANIFEST]
        self.assertEqual(feed, self.assets["example-2026.12.15.1", MANIFEST])
        self.assertIn("archive_sha256", json.loads(feed)["city"])
        self.assertEqual(self.run_publisher(example, NOW + 3 * DAY), ["asn build overdue"])
        self.assertEqual(self.updates, ["example-2026.12.15.1"])

    def test_pending_first_feed_rechecks_both_schedules(self) -> None:
        """Keep a pending release out of the first feed if its ASN build has expired."""
        self.write_archive("city", NOW - 4 * DAY)
        self.write_archive("asn", NOW)
        self.fail_feed = True
        with self.assertRaisesRegex(Failure, "branch moved"):
            self.run_publisher(example, NOW)
        self.fail_feed = False
        later = NOW + 2 * DAY
        self.assertEqual(self.run_publisher(example, later), [])
        self.assertFalse(self.feeds)
        self.write_archive("asn", later)
        self.assertEqual(self.run_publisher(example, later), [])
        self.assertEqual(self.updates, ["example-2026.12.17.1"])
        name = example.filenames["city"]
        self.assertEqual(self.assets["example-2026.12.15.1", name], self.assets[self.updates[0], name])

    def test_upgrade_from_unlinked_feed(self) -> None:
        """Keep an older v1 feed intact until a new build gives both archives fresh links."""
        self.write_archive("city", NOW)
        self.write_archive("asn", NOW)
        self.run_publisher(example, NOW)
        path = "example/" + MANIFEST
        prior = json.loads(self.feeds[path])
        for key in example.filenames:
            del prior[key]["download_url"]
        legacy = json.dumps(prior).encode()
        self.feeds[path] = self.assets[prior["tag"], MANIFEST] = legacy
        self.assertEqual(self.run_publisher(example, NOW), [])
        self.assertEqual(self.feeds[path], legacy)

        self.write_archive("asn", NOW + DAY)
        self.assertEqual(self.run_publisher(example, NOW + DAY), [])
        current = json.loads(self.feeds[path])
        self.assertEqual(current["tag"], "example-2026.12.16.1")
        for key, name in example.filenames.items():
            self.assertEqual(
                current[key]["download_url"],
                f"https://github.com/GilbN/geometrikks-geoip/releases/download/example-2026.12.16.1/{name}",
            )
        self.assertEqual(self.assets[prior["tag"], MANIFEST], legacy)

    def test_reject_incorrect_download_links(self) -> None:
        """Reject partial links and links to another host, tag or edition."""
        self.write_archive("city", NOW)
        self.write_archive("asn", NOW)
        self.run_publisher(example, NOW)
        value = json.loads(self.feeds["example/" + MANIFEST])
        url = value["city"].pop("download_url")
        with self.assertRaisesRegex(Failure, "invalid city manifest record"):
            example.parse_manifest(json.dumps(value).encode())
        for wrong in (
            url.replace("github.com", "example.org"),
            url.replace(value["tag"], "example-2026.12.14.1"),
            value["asn"]["download_url"],
        ):
            value["city"]["download_url"] = wrong
            with self.subTest(url=wrong), self.assertRaisesRegex(Failure, "invalid city manifest record"):
                example.parse_manifest(json.dumps(value).encode())
