"""Verify a provider's release assets before updating its feed."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from . import github
from .files import MANIFEST, MANIFEST_LIMIT, Failure, Record, Records, digest, require


@dataclass(frozen=True)
class Manifest:
    """A provider's release tag and the verified metadata for each edition."""

    tag: str
    records: Records


@dataclass(frozen=True)
class Publisher:
    """Apply one provider's archive, freshness and attribution rules to its releases and feed."""

    provider: str
    filenames: dict[str, str]
    archive_limit: int
    inspect: Callable[[Path, str, datetime], Record]
    cutoff: Callable[[str, datetime], float]
    alert_cutoff: Callable[[str, datetime], float]
    notes: Callable[[Records], str]

    def tag_order(self, tag: str) -> tuple[date, int]:
        """Validate the provider tag and return its date and numeric revision for sorting."""
        require(isinstance(tag, str) and tag.startswith(self.provider + "-"), "invalid release tag")
        suffix = tag.removeprefix(self.provider + "-")
        match = re.fullmatch(r"(\d{4}\.\d{2}\.\d{2})\.([1-9][0-9]*)", suffix, re.ASCII)
        if not match:
            raise Failure("invalid release tag")
        try:
            return datetime.strptime(match[1], "%Y.%m.%d").date(), int(match[2])
        except ValueError:
            raise Failure("invalid release date") from None

    def next_tag(self, reserved: set[str], now: datetime) -> str:
        """Choose the next revision after all published and draft tags for the UTC date."""
        revisions = [rev for day, rev in map(self.tag_order, reserved) if day == now.date()]
        return f"{self.provider}-{now:%Y.%m.%d}.{max(revisions, default=0) + 1}"

    def encode_manifest(self, tag: str, records: Records) -> bytes:
        """Encode the feed as UTF-8 JSON and verify that it preserves every record before upload."""
        require(records.keys() == self.filenames.keys(), "invalid manifest editions")
        value: dict[str, object] = {"schema": 1, "provider": self.provider, "tag": tag}
        for key, record in records.items():
            value[key] = {
                "download_url": github.asset_url(tag, self.filenames[key]),
                "build_epoch": record.build_epoch,
                "size": record.size,
                "archive_sha256": record.archive_sha256,
                "mmdb_sha256": record.mmdb_sha256,
            }
        raw = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()
        require(len(raw) <= MANIFEST_LIMIT, "manifest exceeds size limit")
        require(self.parse_manifest(raw, tag).records == records, "manifest changed the database records")
        return raw

    def parse_manifest(self, data: bytes, tag: str | None = None) -> Manifest:
        """Check the schema, provider, tag and edition records before using a manifest."""
        try:
            value = json.loads(data.decode("utf-8"))
        except ValueError:
            raise Failure("invalid manifest JSON") from None
        require(
            isinstance(value, dict)
            and set(value) == {"schema", "provider", "tag", *self.filenames}
            and type(value["schema"]) is int
            and value["schema"] == 1
            and value["provider"] == self.provider
            and (tag is None or value["tag"] == tag),
            "invalid release manifest",
        )
        self.tag_order(value["tag"])
        # Earlier v1 releases omitted links from every edition.
        fields = {"build_epoch", "size", "archive_sha256", "mmdb_sha256"}
        if any(isinstance(value[key], dict) and "download_url" in value[key] for key in self.filenames):
            fields.add("download_url")
        records: Records = {}
        for key, filename in self.filenames.items():
            record = value[key]
            require(
                isinstance(record, dict)
                and set(record) == fields
                and (
                    "download_url" not in record
                    or record["download_url"] == github.asset_url(value["tag"], filename)
                )
                and type(record["build_epoch"]) is int
                and record["build_epoch"] > 0
                and type(record["size"]) is int
                and 0 < record["size"] <= self.archive_limit
                and all(
                    isinstance(record[field], str) and re.fullmatch("[0-9a-f]{64}", record[field])
                    for field in ("archive_sha256", "mmdb_sha256")
                ),
                f"invalid {key} manifest record",
            )
            records[key] = Record(
                build_epoch=record["build_epoch"],
                size=record["size"],
                archive_sha256=record["archive_sha256"],
                mmdb_sha256=record["mmdb_sha256"],
            )
        return Manifest(value["tag"], records)

    def verified_archive(self, directory: Path, manifest: Manifest, key: str, now: datetime) -> Path:
        """Download the original archive by tag and verify it against its manifest record."""
        path = directory / self.filenames[key]
        record = manifest.records[key]
        github.public_asset(manifest.tag, path.name, path, record.size)
        require(digest(path) == record.archive_sha256, f"{key} archive checksum mismatch")
        require(self.inspect(path, key, now) == record, f"{key} database mismatch")
        return path

    def public_manifest(self, release: github.Release, directory: Path) -> bytes:
        """Read the public manifest bytes only from a published, immutable release."""
        require(release.get("immutable") is True and not release["draft"], "expected an immutable release")
        tag = release["tag_name"]
        self.tag_order(tag)
        path = directory / MANIFEST
        github.public_asset(tag, MANIFEST, path, MANIFEST_LIMIT)
        return path.read_bytes()

    def verify_release(
        self,
        release: github.Release,
        directory: Path,
        prior: Manifest | None,
        now: datetime,
        expected: bytes | None = None,
    ) -> tuple[bytes, Manifest]:
        """Check the public manifest and archives before updating the feed.

        At least one edition must advance. Each other edition must match its previous record.
        Return the exact public bytes and the parsed manifest.
        """
        raw = self.public_manifest(release, directory)
        require(expected is None or raw == expected, "public manifest differs from draft")
        manifest = self.parse_manifest(raw, release["tag_name"])
        advanced = False
        for key in self.filenames:
            self.verified_archive(directory, manifest, key, now)
            if not prior or manifest.records[key].build_epoch > prior.records[key].build_epoch:
                advanced = True
            else:
                require(manifest.records[key] == prior.records[key], f"{key} conflict in pending release")
        require(advanced, "pending release has no newer data")
        return raw, manifest

    def select_archives(
        self, source: Path, directory: Path, prior: Manifest | None, now: datetime
    ) -> tuple[Records, list[Path], list[str]]:
        """Return edition records, files to upload and any download or validation failures.

        If any edition advances, reuse verified archives for the other editions.
        An empty file list means no release is necessary.
        """
        records: Records = {}
        failures: list[str] = []
        paths: list[Path] = []
        for key, name in self.filenames.items():
            path = source / name
            old = prior.records[key] if prior else None
            try:
                require(path.is_file(), "download unavailable")
                record = self.inspect(path, key, now)
                if old:
                    require(record.build_epoch >= old.build_epoch, "older build")
                    if record.build_epoch == old.build_epoch:
                        require(
                            record.mmdb_sha256 == old.mmdb_sha256, "different data at the same build time"
                        )
                        continue
                records[key] = record
                paths.append(path)
            except Failure as error:
                failures.append(f"{key} rejected ({error})")

        if not prior:
            require(not failures, ", ".join(failures))
        elif records:
            for key in self.filenames.keys() - records.keys():
                paths.append(self.verified_archive(directory, prior, key, now))
                records[key] = prior.records[key]
        else:
            records = {key: prior.records[key] for key in self.filenames}
        return records, paths, failures

    def current(self, records: Records, now: datetime) -> bool:
        """Return whether each edition meets its cutoff for the first release."""
        return all(records[key].build_epoch >= self.cutoff(key, now) for key in self.filenames)

    def run(self, source: Path, directory: Path, now: datetime, *, target: str | None) -> list[str]:
        """Check the candidate files and return overdue alerts and recoverable edition errors.

        Raise Failure if a required check fails, such as when the first release lacks an edition.
        Only a manual run with a target commit can create the first feed.
        Recover pending releases before publishing new data. Check runs leave GitHub unchanged.
        """
        previous, _ = github.read_feed(self.provider)
        if previous is None and target and not github.is_manual_run():
            print("Checking files only. Run the workflow with Publish selected to create the first feed.")
            target = None
        releases, reserved = github.inventory(self.provider)
        prior = None
        if previous is not None:
            prior = self.parse_manifest(previous)
            tag = prior.tag
            require(tag in releases, "feed points to a missing release")
            require(
                self.public_manifest(releases[tag], directory) == previous,
                "feed differs from the published manifest",
            )
        pending = [tag for tag in releases if not prior or self.tag_order(tag) > self.tag_order(prior.tag)]
        require(len(pending) <= 1, "multiple pending releases need maintainer review")
        if pending:
            require(target, "Run the workflow with Publish selected to recover the pending release.")
            raw, prior = self.verify_release(releases[pending[0]], directory, prior, now)
            # An older release can supply one current edition while the others catch up.
            if previous is not None or self.current(prior.records, now):
                github.update_feed(self.provider, previous, raw, prior.tag)
                previous = raw

        records, paths, failures = self.select_archives(source, directory, prior, now)
        failures.extend(
            f"{key} build overdue"
            for key in self.filenames
            if records[key].build_epoch < self.alert_cutoff(key, now)
        )
        if previous is None and not self.current(records, now):
            print("Waiting for all databases to be current before the first release.")
            return failures
        if not paths:
            print("No new database builds.")
            return failures

        tag = self.next_tag(reserved, now)
        require(not prior or self.tag_order(tag) > self.tag_order(prior.tag), "publication date regressed")
        raw = self.encode_manifest(tag, records)
        path = directory / MANIFEST
        path.write_bytes(raw)
        print("Candidate", tag)
        notes = self.notes(records)
        print(notes)
        if target:
            release = github.publish(tag, [*paths, path], notes, target)
            self.verify_release(release, directory, prior, now, raw)
            github.update_feed(self.provider, previous, raw, tag)
            print("Updated feed to", tag)
        return failures
