"""Publish a complete IP2Location release, then point the feed at it."""

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import github_release as github
from archive import (
    EDITIONS,
    MANIFEST,
    MANIFEST_LIMIT,
    ZIP_LIMIT,
    Failure,
    digest,
    inspect_zip,
    require,
)


def tag_order(tag):
    match = re.fullmatch(r"ip2location-(\d{4}\.\d{2}\.\d{2})\.([1-9][0-9]*)", tag, re.ASCII)
    require(match, "invalid IP2Location tag")
    return datetime.strptime(match[1], "%Y.%m.%d").date(), int(match[2])


def next_tag(reserved, now):
    revisions = [rev for day, rev in map(tag_order, reserved) if day == now.date()]
    return f"{github.PREFIX}{now:%Y.%m.%d}.{max(revisions, default=0) + 1}"


def parse_manifest(data, tag=None):
    value = json.loads(data.decode("utf-8"))
    require(
        set(value) == {"schema", "provider", "tag", *EDITIONS}
        and type(value["schema"]) is int
        and value["schema"] == 1
        and value["provider"] == "ip2location"
        and (tag is None or value["tag"] == tag),
        "invalid release manifest",
    )
    tag_order(value["tag"])
    for key in EDITIONS:
        record = value[key]
        require(
            set(record) == {"build_epoch", "size", "zip_sha256", "mmdb_sha256"}
            and type(record["build_epoch"]) is int and record["build_epoch"] > 0
            and type(record["size"]) is int and 0 < record["size"] <= ZIP_LIMIT
            and all(re.fullmatch("[0-9a-f]{64}", record[field]) for field in ("zip_sha256", "mmdb_sha256")),
            f"invalid {key} manifest record",
        )
    return value


def verified_archive(directory, manifest, key, now):
    edition = EDITIONS[key]
    path = directory / edition.filename
    record = manifest[key]
    github.public_asset(manifest["tag"], path.name, path, record["size"])
    require(digest(path) == record["zip_sha256"], f"{key} archive checksum mismatch")
    require(inspect_zip(path, edition, now) == record, f"{key} database mismatch")
    return path


def public_manifest(release, directory):
    require(release["immutable"] and not release["draft"], "enable immutable releases before publishing")
    tag = release["tag_name"]
    tag_order(tag)
    path = directory / MANIFEST
    github.public_asset(tag, MANIFEST, path, MANIFEST_LIMIT)
    return path.read_bytes()


def promote(release, directory, prior, previous, now, expected=None):
    raw = public_manifest(release, directory)
    require(expected is None or raw == expected, "public manifest differs from draft")
    manifest = parse_manifest(raw, release["tag_name"])
    advanced = False
    for key in EDITIONS:
        verified_archive(directory, manifest, key, now)
        if not prior or manifest[key]["build_epoch"] > prior[key]["build_epoch"]:
            advanced = True
        else:
            require(manifest[key] == prior[key], f"{key} conflict in pending release")
    require(advanced, "pending release has no newer data")
    github.update_feed(previous, raw, manifest["tag"])
    print("Updated feed to", manifest["tag"])
    return manifest


def release_date(now):
    return now.replace(day=1 if now.day < 15 else 15, hour=0, minute=0, second=0, microsecond=0)


def overdue(records, now):
    due = release_date(now)
    if now < due + timedelta(days=1):
        return []
    return [
        f"{key} build overdue"
        for key in EDITIONS
        if records[key]["build_epoch"] < (due - timedelta(days=1)).timestamp()
    ]


def select_archives(source, directory, prior, now):
    records = {}
    failures = []
    paths = []
    for key, edition in EDITIONS.items():
        path = source / edition.filename
        old = prior[key] if prior else None
        try:
            require(path.is_file(), "download unavailable")
            record = inspect_zip(path, edition, now)
            if old:
                require(record["build_epoch"] >= old["build_epoch"], "older build")
                if record["build_epoch"] == old["build_epoch"]:
                    require(record["mmdb_sha256"] == old["mmdb_sha256"], "different data at the same build time")
                    continue
            records[key] = record
            paths.append(path)
        except Failure as error:
            failures.append(f"{key} rejected ({error})")

    if not prior:
        require(not failures, ", ".join(failures))
        cutoff = (release_date(now) - timedelta(days=1)).timestamp()
        if any(records[key]["build_epoch"] < cutoff for key in EDITIONS):
            print("Waiting for two current databases before the first release.")
            return records, [], failures
    elif records:
        for key in EDITIONS.keys() - records.keys():
            paths.append(verified_archive(directory, prior, key, now))
            records[key] = prior[key]
    else:
        records = {key: prior[key] for key in EDITIONS}
    return records, paths, failures


def release_notes(records):
    dates = [
        f"- {key.upper() if key == 'asn' else 'DB11 City'} built "
        f"{datetime.fromtimestamp(records[key]['build_epoch'], UTC):%Y-%m-%d %H:%M UTC}"
        for key in EDITIONS
    ]
    credit = Path(__file__).with_name("NOTICE.md").read_text()
    return "\n".join(dates) + "\n\n" + credit


def run(source: Path, directory: Path, now: datetime, *, publish: bool):
    previous, _ = github.read_feed()
    releases, reserved = github.inventory()
    prior = None
    if previous is not None:
        prior = parse_manifest(previous)
        tag = prior["tag"]
        require(tag in releases, "feed points to a missing release")
        require(public_manifest(releases[tag], directory) == previous, "feed differs from the published manifest")
    pending = sorted(
        (tag for tag in releases if not prior or tag_order(tag) > tag_order(prior["tag"])),
        key=tag_order,
    )
    require(len(pending) <= 1, "multiple pending releases need maintainer review")
    if pending:
        require(publish, "pending release needs a publishing run to recover the feed")
        recovered = promote(releases[pending[0]], directory, prior, previous, now)
        return overdue(recovered, now)

    records, paths, failures = select_archives(source, directory, prior, now)
    failures.extend(overdue(records, now))
    if not paths:
        if prior:
            print("No new database builds.")
        return failures

    tag = next_tag(reserved, now)
    require(not prior or tag_order(tag) > tag_order(prior["tag"]), "publication date regressed")
    manifest = {"schema": 1, "provider": "ip2location", "tag": tag, **records}
    raw = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    path = directory / MANIFEST
    path.write_bytes(raw)
    print("Candidate", tag)
    notes = release_notes(records)
    print(notes)
    if publish:
        release = github.publish(tag, [*paths, path], notes)
        promote(release, directory, prior, previous, now, raw)
    return failures


if __name__ == "__main__":
    try:
        with TemporaryDirectory() as temporary:
            errors = run(Path(sys.argv[1]), Path(temporary), datetime.now(UTC), publish=sys.argv[2] == "publish")
    except Failure as error:
        errors = [str(error)]
    except Exception as error:  # noqa: BLE001 - Log the category without URLs or response bodies.
        errors = [f"unexpected {type(error).__name__} during publication"]
    for message in errors:
        print(f"::error::{message}")
    sys.exit(bool(errors))
