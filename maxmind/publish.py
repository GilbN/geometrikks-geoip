"""Publish MaxMind GeoLite2 City and ASN together."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from publisher.cli import main
from publisher.files import Record, Records, require
from publisher.release import Publisher

from .archive import ARCHIVE_LIMIT, EDITIONS, inspect_tar

EASTERN = ZoneInfo("America/New_York")
RELEASE_DAYS = {"city": {1, 4}, "asn": {0, 1, 2, 3, 4}}
RETENTION = timedelta(days=25)
JOB_TIMEOUT = timedelta(minutes=20)


def expired(record: Record, now: datetime) -> bool:
    """Count from the MMDB build so a delayed download or a new tag cannot extend retention."""
    return record.build_epoch <= (now - RETENTION).timestamp()


def inspect_for_publication(path: Path, key: str, now: datetime) -> Record:
    """Apply the same age limit to downloads, reused archives and pending releases."""
    record = inspect_tar(path, key, now)
    require(not expired(record, now), f"{key} build reached the 25-day limit")
    # Cleanup removes the tag from inventory, but GitHub reserves its name forever.
    # Keep every build valid through the tag's UTC day and any job that crosses midnight.
    midnight = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    require(
        not expired(record, max(midnight, now + JOB_TIMEOUT)),
        f"{key} build expires before the publication window ends",
    )
    return record


def cutoff(key: str, now: datetime) -> float:
    """Require a build from the latest scheduled date, including today in US Eastern time."""
    day = now.astimezone(EASTERN).date()
    while day.weekday() not in RELEASE_DAYS[key]:
        day -= timedelta(days=1)
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC).timestamp()


def alert_cutoff(key: str, now: datetime) -> float:
    """Allow the full Eastern release day before reporting a late build."""
    return cutoff(key, now.astimezone(EASTERN) - timedelta(days=1))


def release_notes(records: Records) -> str:
    """Show each build time in UTC and include the MaxMind attribution."""
    dates = [
        f"- {database.database_type} built "
        f"{datetime.fromtimestamp(records[key].build_epoch, UTC):%Y-%m-%d %H:%M UTC}"
        for key, database in EDITIONS.items()
    ]
    credit = Path(__file__).with_name("NOTICE.md").read_text(encoding="utf-8")
    return "\n".join(dates) + "\n\n" + credit


publisher = Publisher(
    provider="maxmind",
    filenames={key: f"{database.database_type}.tar.gz" for key, database in EDITIONS.items()},
    archive_limit=ARCHIVE_LIMIT,
    inspect=inspect_for_publication,
    cutoff=cutoff,
    alert_cutoff=alert_cutoff,
    notes=release_notes,
)


if __name__ == "__main__":
    main(publisher)
