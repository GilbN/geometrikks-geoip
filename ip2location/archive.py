"""Check original IP2Location archives without extracting paths onto disk."""

import hashlib
import io
import re
import stat
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import maxminddb

from publisher.files import Failure, Record, digest, require

MIB = 1024 * 1024
ZIP_LIMIT = 128 * MIB


@dataclass(frozen=True)
class Edition:
    """The vendor package code, ZIP filename and MMDB type for one database."""

    package: str
    filename: str
    database_type: str


EDITIONS = {
    "city": Edition("DB11LITEMMDB", "IP2LOCATION-LITE-DB11.MMDB.ZIP", "GeoLite2-City"),
    "asn": Edition("DBASNLITEMMDB", "IP2LOCATION-LITE-ASN.MMDB.ZIP", "GeoLite2-ASN"),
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
        with maxminddb.open_database(io.BytesIO(data)) as reader:
            metadata = reader.metadata()
            require(metadata.database_type == edition.database_type, "wrong database type")
            require(metadata.ip_version == 6, "expected IPv4 and IPv6")
            build = metadata.build_epoch
            require(type(build) is int and 0 < build <= now.timestamp(), "invalid build time")
            for address in ("8.8.8.8", "2001:4860:4860::8888"):
                record = reader.get(address)
                if not isinstance(record, dict):
                    raise Failure("lookup failed")
                if edition == EDITIONS["city"]:
                    location = record.get("location", {})
                    if not isinstance(location, dict):
                        raise Failure("missing coordinates")
                    for field, limit in (("latitude", 90), ("longitude", 180)):
                        value = location.get(field)
                        require(
                            isinstance(value, (int, float))
                            and not isinstance(value, bool)
                            and -limit <= value <= limit,
                            f"invalid {field}",
                        )
                else:
                    asn = record.get("autonomous_system_number")
                    require(type(asn) is int and 0 < asn < 2**32, "invalid ASN")
    except Failure:
        raise
    except Exception:  # noqa: BLE001 - Keep parser errors from vendor data out of job logs.
        raise Failure("unreadable ZIP or MMDB") from None
    return Record(
        build_epoch=build,
        size=size,
        archive_sha256=digest(path),
        mmdb_sha256=hashlib.sha256(data).hexdigest(),
    )
