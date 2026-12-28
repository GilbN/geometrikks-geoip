"""Check original IP2Location archives without extracting paths onto disk."""

import re
import stat
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from publisher.files import Failure, Record, require
from publisher.mmdb import Database

MIB = 1024 * 1024
ZIP_LIMIT = 128 * MIB


@dataclass(frozen=True)
class Edition:
    """The vendor package code, ZIP filename and MMDB type for one database."""

    package: str
    filename: str
    database: Database


EDITIONS = {
    "city": Edition("DB11LITEMMDB", "IP2LOCATION-LITE-DB11.MMDB.ZIP", Database("GeoLite2-City", "city")),
    "asn": Edition("DBASNLITEMMDB", "IP2LOCATION-LITE-ASN.MMDB.ZIP", Database("GeoLite2-ASN", "asn")),
}


def check_notices(notices: dict[str, bytes]) -> None:
    """Require a README, Hexasoft copyright notice and CC BY-SA 4.0 license."""
    text = b"\n".join(notices.values()).lower()
    require(any("readme" in name for name in notices), "missing README")
    require(
        b"hexasoft" in text and any(mark in text for mark in (b"copyright", b"(c)", b"\xa9")),
        "missing copyright",
    )
    require(
        any(
            b"creativecommons.org/licenses/by-sa/4.0" in content.lower()
            or re.search(rb"(?:attribution[\s-]*sharealike|cc by-sa)[\s-]*4\.0", content.lower())
            for name, content in notices.items()
            if any(marker in name for marker in ("license", "licence", "cc-by-sa", "creative-commons"))
        ),
        "missing CC BY-SA 4.0 license",
    )


def read_members(path: Path, edition: Edition) -> bytes:
    """Return the expected MMDB bytes after checking ZIP paths, sizes and notices."""
    with zipfile.ZipFile(path) as archive:
        require(len(archive.infolist()) <= 32, "too many ZIP members")
        require(sum(entry.file_size for entry in archive.infolist()) <= 256 * MIB, "ZIP expands too far")
        names: set[str] = set()
        notices: dict[str, bytes] = {}
        database = None
        for entry in archive.infolist():
            name = entry.filename
            key = name.casefold()
            require(
                name == entry.orig_filename
                and name not in ("", ".", "..")
                and not any(char in name for char in "/\\:")
                and key not in names
                and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                and not entry.is_dir()
                and not entry.flag_bits & 1,
                "unsafe or duplicate ZIP member",
            )
            names.add(key)
            if key.endswith(".mmdb"):
                require(name == edition.filename.removesuffix(".ZIP"), "wrong database filename")
            else:
                require(entry.file_size <= MIB, "oversized notice")
            with archive.open(entry) as stream:
                data = stream.read(entry.file_size + 1)
            require(len(data) == entry.file_size, "incorrect ZIP member size")
            if key.endswith(".mmdb"):
                database = data
            else:
                notices[key] = data
        check_notices(notices)
        if not database:
            raise Failure("missing database")
        return database


def inspect_zip(path: Path, edition: Edition, now: datetime) -> Record:
    """Check the edition, build time and sample IPv4 and IPv6 lookups.

    Return the archive size, build time and hashes of the ZIP and MMDB.
    """
    size = path.stat().st_size
    require(0 < size <= ZIP_LIMIT, "invalid ZIP size")
    try:
        data = read_members(path, edition)
    except Failure:
        raise
    except Exception:  # noqa: BLE001 - Keep parser errors from vendor data out of job logs.
        raise Failure("unreadable ZIP") from None
    return edition.database.inspect(path, data, now)
