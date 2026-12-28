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

MIB = 1024 * 1024
ZIP_LIMIT = 128 * MIB
MANIFEST_LIMIT = 64 * 1024
MANIFEST = "manifest-v1.json"


@dataclass(frozen=True)
class Edition:
    package: str
    filename: str
    database_type: str


EDITIONS = {
    "city": Edition("DB11LITEMMDB", "IP2LOCATION-LITE-DB11.MMDB.ZIP", "GeoLite2-City"),
    "asn": Edition("DBASNLITEMMDB", "IP2LOCATION-LITE-ASN.MMDB.ZIP", "GeoLite2-ASN"),
}


class Failure(Exception):
    """Only fixed messages and validated identifiers may reach the workflow log."""


def require(condition, message):
    if not condition:
        raise Failure(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_notices(notices):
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
    with zipfile.ZipFile(path) as archive:
        require(len(archive.infolist()) <= 32, "too many ZIP members")
        require(sum(entry.file_size for entry in archive.infolist()) <= 256 * MIB, "ZIP expands too far")
        names = set()
        notices = {}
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
                database = archive.read(entry)
            else:
                require(entry.file_size <= MIB, "oversized notice")
                notices[key] = archive.read(entry)
        check_notices(notices)
        require(database, "missing database")
        return database


def inspect_zip(path: Path, edition: Edition, now: datetime) -> dict:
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
                require(isinstance(record, dict), "lookup failed")
                if edition == EDITIONS["city"]:
                    location = record.get("location", {})
                    require("latitude" in location and "longitude" in location, "missing coordinates")
                else:
                    require(record.get("autonomous_system_number", 0) > 0, "missing ASN")
    except Failure:
        raise
    except Exception:  # noqa: BLE001 - Keep parser errors from vendor data out of job logs.
        raise Failure("unreadable ZIP or MMDB") from None
    return {
        "size": size,
        "build_epoch": build,
        "zip_sha256": digest(path),
        "mmdb_sha256": hashlib.sha256(data).hexdigest(),
    }
