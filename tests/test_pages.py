"""Check the files GitHub Pages publishes from a feed snapshot."""

from datetime import UTC, datetime

from ip2location.publish import publisher
from pages.build import build
from publisher import github
from publisher.files import MANIFEST, Failure, Record
from tests.fixtures import GitHubWorkspace


class PagesTests(GitHubWorkspace):
    """Build the site without contacting GitHub or a database vendor."""

    def setUp(self) -> None:
        """Give the feed and its immutable release the same manifest, including extra whitespace."""
        super().setUp()
        self.tag = "ip2location-2026.12.28.1"
        self.records = {
            "city": Record(int(datetime(2026, 12, 14, 20, tzinfo=UTC).timestamp()), 42, "a" * 64, "b" * 64),
            "asn": Record(int(datetime(2026, 12, 1, tzinfo=UTC).timestamp()), 23, "c" * 64, "d" * 64),
        }
        self.raw = publisher.encode_manifest(self.tag, self.records) + b"\n"
        self.releases[self.tag] = github.Release(
            id=1, tag_name=self.tag, draft=False, immutable=True, assets=[]
        )
        self.assets[self.tag, MANIFEST] = self.raw
        self.feed = self.source / publisher.provider / MANIFEST
        self.feed.parent.mkdir()
        self.feed.write_bytes(self.raw)

    def test_exact_feed_and_independent_builds(self) -> None:
        """Keep the public bytes and each edition's own update window and hashes."""
        (self.feed.parent / "private.txt").write_text("not a feed")
        output = self.source / "site"
        build(self.source, output)
        self.assertEqual((output / publisher.provider / MANIFEST).read_bytes(), self.raw)
        self.assertFalse((output / publisher.provider / "private.txt").exists())
        html = (output / "index.html").read_text()
        self.assertNotIn("maxmind/", html)
        for key, record in self.records.items():
            self.assertIn(f"/download/{self.tag}/{publisher.filenames[key]}", html)
            self.assertIn(record.archive_sha256, html)
            self.assertIn(record.mmdb_sha256, html)
        for key, due, late in (("city", "2027-01-01", "2027-01-02"), ("asn", "2026-12-15", "2026-12-16")):
            self.assertIn(
                f'class="{key}" data-due="{due}T00:00:00+00:00" data-late="{late}T00:00:00+00:00"', html
            )

    def test_invalid_feed_stops_build(self) -> None:
        """Stop deployment if a provider manifest fails validation."""
        self.feed.write_bytes(b"{}")
        with self.assertRaisesRegex(Failure, "invalid release manifest"):
            build(self.source, self.source / "site")

    def test_feed_requires_immutable_release(self) -> None:
        """Reject a missing or mutable release even when the feed has valid fields."""
        self.releases[self.tag]["immutable"] = False
        with self.assertRaisesRegex(Failure, "immutable release"):
            build(self.source, self.source / "mutable")
        self.releases.clear()
        with self.assertRaisesRegex(Failure, "release not found"):
            build(self.source, self.source / "missing")

    def test_feed_requires_exact_public_bytes(self) -> None:
        """Reject a valid feed if even one byte differs from the release."""
        self.feed.write_bytes(self.raw[:-1])
        with self.assertRaisesRegex(Failure, "feed differs"):
            build(self.source, self.source / "site")

    def test_invalid_feed_paths(self) -> None:
        """Reject broken links and directories before reading any feed content."""
        self.feed.unlink()
        self.feed.symlink_to("missing")
        with self.assertRaisesRegex(Failure, "unexpected feed link"):
            build(self.source, self.source / "link")
        self.feed.unlink()
        self.feed.mkdir()
        with self.assertRaisesRegex(Failure, "invalid feed file"):
            build(self.source, self.source / "directory")
