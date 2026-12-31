"""Check GeoLite2 archives in memory and keep the original files intact."""

import gzip
import re
import tarfile
from datetime import datetime
from pathlib import Path

from publisher.files import Failure, Record, require
from publisher.mmdb import Database

MIB = 1024 * 1024
ARCHIVE_LIMIT = 128 * MIB
DATABASE_LIMIT = 256 * MIB
BLOCK = tarfile.BLOCKSIZE
EDITIONS = {
    "city": Database("GeoLite2-City", "city"),
    "asn": Database("GeoLite2-ASN", "asn"),
}


def read_members(path: Path, edition: str) -> bytes:
    """Read one dated directory with the expected MMDB and MaxMind notices.

    Check each header before reading its payload. Extended headers can override
    paths and sizes, so accept only plain files and the directory itself.
    """
    database = f"{edition}.mmdb"
    allowed = {database, "COPYRIGHT.txt", "LICENSE.txt", "README.txt"}
    files: dict[str, bytes] = {}
    root = None
    seen_directory = False
    with gzip.open(path, "rb") as stream:
        while (header := stream.read(BLOCK)) != bytes(BLOCK):
            entry = tarfile.TarInfo.frombuf(header, "utf-8", "strict")
            folder, separator, name = entry.name.partition("/")
            if root is None:
                require(re.fullmatch(rf"{edition}_[0-9]{{8}}", folder), "invalid archive directory")
                datetime.strptime(folder[-8:], "%Y%m%d")
                root = folder
            require(folder == root, "unexpected archive directory")
            if entry.isdir():
                require(not separator and not seen_directory and entry.size == 0, "invalid directory")
                seen_directory = True
                continue
            require(
                entry.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and name in allowed and name not in files,
                "unsafe or duplicate tar member",
            )
            limit = DATABASE_LIMIT if name == database else MIB
            require(0 < entry.size <= limit, "invalid tar member size")
            files[name] = stream.read(entry.size)
            require(len(files[name]) == entry.size, "truncated tar member")
            padding = -entry.size % BLOCK
            require(stream.read(padding) == bytes(padding), "invalid tar padding")

        # Read through the gzip checksum and reject a second archive after the end marker.
        tail = stream.read(MIB + 1)
        require(BLOCK <= len(tail) <= MIB and len(tail) % BLOCK == 0 and not any(tail), "invalid tar end")

    require(b"maxmind" in files.get("COPYRIGHT.txt", b"").lower(), "missing MaxMind copyright")
    license_text = files.get("LICENSE.txt", b"").lower()
    require(b"license" in license_text or b"eula" in license_text, "missing license")
    require(database in files, "missing database")
    return files[database]


def inspect_tar(path: Path, key: str, now: datetime) -> Record:
    """Check the compressed archive, then verify the edition, build time and sample lookups."""
    require(0 < path.stat().st_size <= ARCHIVE_LIMIT, "invalid archive size")
    database = EDITIONS[key]
    try:
        data = read_members(path, database.database_type)
    except Failure:
        raise
    except Exception:  # noqa: BLE001 - Archive errors can contain untrusted filenames.
        raise Failure("unreadable GeoLite2 archive") from None
    return database.inspect(path, data, now)
