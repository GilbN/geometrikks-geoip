"""Publish IP2Location LITE City and ASN together."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from publisher.cli import main
from publisher.files import Records
from publisher.release import Publisher

from .archive import EDITIONS, ZIP_LIMIT, inspect_zip

DAY = timedelta(days=1)


def cutoff(now: datetime) -> float:
    """Return the earliest build time in Unix seconds that counts as current for this cycle."""
    due = now.replace(day=1 if now.day < 15 else 15, hour=0, minute=0, second=0, microsecond=0)
    return (due - DAY).timestamp()


def release_notes(records: Records) -> str:
    """List each edition's UTC build time and include the vendor attribution."""
    dates = [
        f"- {key.upper() if key == 'asn' else 'DB11 City'} built "
        f"{datetime.fromtimestamp(records[key].build_epoch, UTC):%Y-%m-%d %H:%M UTC}"
        for key in EDITIONS
    ]
    credit = Path(__file__).with_name("NOTICE.md").read_text(encoding="utf-8")
    return "\n".join(dates) + "\n\n" + credit


publisher = Publisher(
    provider="ip2location",
    filenames={key: edition.filename for key, edition in EDITIONS.items()},
    archive_limit=ZIP_LIMIT,
    inspect=lambda path, key, now: inspect_zip(path, EDITIONS[key], now),
    cutoff=lambda key, now: cutoff(now),
    alert_cutoff=lambda key, now: cutoff(now - DAY),
    notes=release_notes,
)


if __name__ == "__main__":
    main(publisher)
