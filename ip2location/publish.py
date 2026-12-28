"""Publish IP2Location LITE City and ASN together."""

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from publisher.files import Failure, Records, require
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
    archive_hash="zip_sha256",
    inspect=lambda path, key, now: inspect_zip(path, EDITIONS[key], now),
    cutoff=lambda key, now: cutoff(now),
    alert_cutoff=lambda key, now: cutoff(now - DAY),
    notes=release_notes,
)


if __name__ == "__main__":
    try:
        require(
            len(sys.argv) == 3 and sys.argv[2] in ("check", "publish"),
            "Specify a directory and check or publish.",
        )
        target = None
        if sys.argv[2] == "publish":
            target = os.environ.get("GITHUB_SHA")
            require(target, "Set GITHUB_SHA to the release commit.")
        with TemporaryDirectory() as temporary:
            errors = publisher.run(Path(sys.argv[1]), Path(temporary), datetime.now(UTC), target=target)
    except Failure as error:
        errors = [str(error)]
    except Exception as error:  # noqa: BLE001 - Log the category without URLs or response bodies.
        errors = [f"unexpected {type(error).__name__} during publication"]
    for message in errors:
        print(f"::error::{message}")
    sys.exit(bool(errors))
