"""Exercise independent City and ASN schedules with a synthetic tar.gz provider."""

import io
import json
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from publisher.files import MANIFEST, Failure, Record
from publisher.mmdb import Database
from publisher.release import Publisher
from tests.fixtures import GitHubWorkspace, mmdb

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
