"""Check the files GitHub Pages publishes from a feed snapshot."""

from datetime import UTC, datetime

from ip2location.publish import publisher
from pages.build import build
from publisher.files import MANIFEST, Failure, Record
from tests.fixtures import Workspace


class PagesTests(Workspace):
    """Build the site without contacting GitHub or a database vendor."""

    def test_exact_feed_and_independent_builds(self) -> None:
        """Keep the public bytes and each edition's own update window and hashes."""
        tag = "ip2location-2026.12.28.1"
        records = {
            "city": Record(int(datetime(2026, 12, 14, 20, tzinfo=UTC).timestamp()), 42, "a" * 64, "b" * 64),
            "asn": Record(int(datetime(2026, 12, 1, tzinfo=UTC).timestamp()), 23, "c" * 64, "d" * 64),
        }
        raw = publisher.encode_manifest(tag, records) + b"\n"
        source = self.source / publisher.provider
        source.mkdir()
        (source / MANIFEST).write_bytes(raw)
        (source / "private.txt").write_text("not a feed")
        output = self.source / "site"
        build(self.source, output)
        self.assertEqual((output / publisher.provider / MANIFEST).read_bytes(), raw)
        self.assertFalse((output / publisher.provider / "private.txt").exists())
        html = (output / "index.html").read_text()
        self.assertNotIn("maxmind/", html)
        for key, record in records.items():
            self.assertIn(f"/download/{tag}/{publisher.filenames[key]}", html)
            self.assertIn(record.archive_sha256, html)
            self.assertIn(record.mmdb_sha256, html)
        self.assertIn('data-due="2027-01-01T00:00:00+00:00"', html)
        self.assertIn('data-late="2026-12-16T00:00:00+00:00"', html)

    def test_invalid_feed_stops_build(self) -> None:
        """Stop deployment if a provider manifest fails validation."""
        source = self.source / publisher.provider
        source.mkdir()
        (source / MANIFEST).write_bytes(b"{}")
        with self.assertRaisesRegex(Failure, "invalid release manifest"):
            build(self.source, self.source / "site")
